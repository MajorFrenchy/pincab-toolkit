#!/usr/bin/env python3
import copy
import contextlib
import glob
from html import escape
import importlib.util
import io
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

try:
    import serial
except Exception:
    serial = None
try:
    from serial.tools import list_ports as serial_list_ports
except Exception:
    serial_list_ports = None

APP_TITLE = "Pincab Toolset"
ROOT = Path(__file__).resolve().parent


def _runtime_roots():
    roots = []
    try:
        roots.append(Path(__file__).resolve().parent)
    except Exception:
        pass

    meipass = getattr(sys, "_MEIPASS", "")
    if meipass:
        roots.append(Path(meipass))

    try:
        exe_dir = Path(sys.executable).resolve().parent
        roots.append(exe_dir)
        roots.append(exe_dir.parent / "Resources")
        roots.append(exe_dir.parent / "Resources" / "_internal")
        roots.append(exe_dir.parent / "Frameworks")
        roots.append(exe_dir.parent / "Frameworks" / "_internal")
    except Exception:
        pass

    ordered = []
    seen = set()
    for r in roots:
        key = str(r)
        if key and key not in seen:
            seen.add(key)
            ordered.append(r)
    return ordered


def _find_dir(*parts):
    for base in _runtime_roots():
        candidate = base.joinpath(*parts)
        if candidate.exists():
            return candidate
    return ROOT.joinpath(*parts)


VENDOR_DIR = _find_dir("vendor")
if VENDOR_DIR.exists() and str(VENDOR_DIR) not in sys.path:
    sys.path.insert(0, str(VENDOR_DIR))

try:
    from pyftdi.gpio import GpioAsyncController
    from pyftdi.ftdi import Ftdi
except Exception:
    GpioAsyncController = None
    Ftdi = None

WEMOS_DIR = _find_dir("firmwares", "wemos")
TEENSY_DIR = _find_dir("firmwares", "teensy")
ASSETS_DIR = _find_dir("assets")
DEFAULT_SAINSMART_SERIAL = "0x0403:0x6001:12345678"
WEMOS_OUTPUT_PIN_MAP = [
    (1, "D5"),
    (2, "D6"),
    (3, "D7"),
    (4, "D8"),
    (5, "D1"),
    (6, "D4"),
    (7, "D2"),
    (8, "D3"),
]
EMBEDDED_ESPTOOL = "__embedded_esptool__"


def serial_ports():
    seen = set()
    ports = []

    def add_port(value):
        p = str(value or "").strip()
        if p and p not in seen:
            seen.add(p)
            ports.append(p)

    if serial_list_ports is not None:
        try:
            for info in serial_list_ports.comports():
                add_port(getattr(info, "device", ""))
        except Exception:
            pass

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
    return [p for p in sorted(ports) if not any(x in p for x in ignore)]


def default_controller_port():
    if sys.platform == "darwin":
        return "/dev/cu.usbserial"
    if sys.platform.startswith("linux"):
        return "/dev/ttyUSB0"
    return "/dev/ttyUSB0"


def command_exists(cmd: str) -> bool:
    return shutil.which(cmd) is not None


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
        str(Path.home() / "Library/Python/3.9/bin/esptool.py"),
        str(Path.home() / "Library/Python/3.10/bin/esptool.py"),
        str(Path.home() / "Library/Python/3.11/bin/esptool.py"),
        str(Path.home() / "Library/Python/3.12/bin/esptool.py"),
        str(Path.home() / "Library/Python/3.9/bin/esptool"),
        str(Path.home() / "Library/Python/3.10/bin/esptool"),
        str(Path.home() / "Library/Python/3.11/bin/esptool"),
        str(Path.home() / "Library/Python/3.12/bin/esptool"),
        "/opt/homebrew/bin/esptool",
        "/usr/local/bin/esptool",
        "/usr/bin/esptool",
    ]
    for c in candidates:
        if os.path.exists(c):
            return c
    return None


def _bundled_tool_path(name: str):
    p = _find_dir("vendor-tools", name)
    if p.exists():
        return str(p)
    return None


def preferred_teensy_cli():
    bundled = _bundled_tool_path("teensy_loader_cli")
    if bundled:
        return bundled
    if command_exists("teensy_loader_cli"):
        return "teensy_loader_cli"
    candidates = [
        "/opt/homebrew/bin/teensy_loader_cli",
        "/usr/local/bin/teensy_loader_cli",
    ]
    for c in candidates:
        if os.path.exists(c):
            return c
    return None


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_TITLE)
        self.resize(920, 600)
        self.setMinimumSize(840, 520)

        self.log_queue = queue.Queue()
        self.worker = None
        self.controllers = []
        self.led_strips = []
        self._loading_strip_form = False
        self.sainsmart_memory_state = None
        self.active_flash_target = None
        self.cabinet_xml_filename_hint = "cabinet.xml"
        self.compact_size = (920, 600)
        self.sainsmart_size = (1180, 820)
        self.config_size = (1180, 820)
        self._auto_maximized_for_sainsmart = False

        root = QWidget()
        self.setCentralWidget(root)
        main_layout = QVBoxLayout(root)

        header = QHBoxLayout()
        refresh_btn = QPushButton("Refresh")
        refresh_btn.clicked.connect(self.refresh_all)
        self.usb_details_btn = QPushButton("USB Details")
        self.usb_details_btn.clicked.connect(self._show_usb_device_details)
        self.toggle_logs_btn = QPushButton("Show Logs")
        self.toggle_logs_btn.clicked.connect(self._toggle_logs)
        header.addWidget(QLabel(f"<b>{APP_TITLE}</b>"))
        header.addStretch(1)
        header.addWidget(self.usb_details_btn)
        header.addWidget(self.toggle_logs_btn)
        header.addWidget(refresh_btn)
        main_layout.addLayout(header)

        self.tabs = QTabWidget()
        self.tabs.currentChanged.connect(self._on_tab_changed)
        main_layout.addWidget(self.tabs, 1)

        self.wemos_tab = QWidget()
        self.teensy_tab = QWidget()
        self.sainsmart_tab = QWidget()
        self.config_tab = QWidget()
        self.tabs.addTab(self.wemos_tab, "Wemos Flasher")
        self.tabs.addTab(self.teensy_tab, "Teensy Flasher")
        self.tabs.addTab(self.sainsmart_tab, "Sainsmart")
        self.tabs.addTab(self.config_tab, "Cabinet Configurator")

        self._build_wemos_ui()
        self._build_teensy_ui()
        self._build_sainsmart_ui()
        self._build_config_ui()

        self.log_wrap = QWidget()
        log_layout = QVBoxLayout(self.log_wrap)
        log_layout.setContentsMargins(0, 0, 0, 0)
        log_layout.addWidget(QLabel("Logs"))
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(90)
        log_layout.addWidget(self.log)
        self.log_wrap.setVisible(False)
        main_layout.addWidget(self.log_wrap)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._drain_log_queue)
        self.timer.start(120)

        self.refresh_all()

    def _toggle_logs(self):
        showing = not self.log_wrap.isVisible()
        self.log_wrap.setVisible(showing)
        self.toggle_logs_btn.setText("Hide Logs" if showing else "Show Logs")

    def _on_tab_changed(self, idx: int):
        tab_name = self.tabs.tabText(idx)
        if tab_name in ("Sainsmart", "Cabinet Configurator"):
            if not self.isMaximized():
                self._auto_maximized_for_sainsmart = True
                self.showMaximized()
            return

        if self._auto_maximized_for_sainsmart and self.isMaximized():
            self.showNormal()
            self._auto_maximized_for_sainsmart = False

        self.resize(self.compact_size[0], self.compact_size[1])

    def _show_usb_device_details(self):
        devices = self._collect_usb_devices_by_tokens()
        ports = serial_ports()
        lines = [
            "USB Device Details",
            "",
            f"Detected USB devices with IDs: {len(devices)}",
            f"Detected serial ports: {len(ports)}",
        ]
        if ports:
            lines.append("Ports: " + ", ".join(ports))
        lines.append("")

        if not devices:
            lines.append("No detailed USB device entries found.")
            lines.append("Try reconnecting your device and clicking Refresh.")
        else:
            for idx, dev in enumerate(devices, 1):
                serial = dev.get("serial", "")
                serial_norm = serial.lower().strip() if serial and serial != "Unknown" else ""
                matched_ports = []
                if serial_norm:
                    matched_ports = [p for p in ports if serial_norm in p.lower()]
                lines.extend(
                    [
                        f"[{idx}] {dev.get('name', 'Unknown')}",
                        f"  Path: {dev.get('path', 'Unknown')}",
                        f"  Vendor ID: {dev.get('vendor', 'Unknown')}",
                        f"  Product ID: {dev.get('product', 'Unknown')}",
                        f"  Manufacturer: {dev.get('manufacturer', 'Unknown')}",
                        f"  Serial: {serial or 'Unknown'}",
                        f"  Location ID: {dev.get('location_id', 'Unknown')}",
                        f"  Version: {dev.get('version', 'Unknown')}",
                        f"  Speed: {dev.get('speed', 'Unknown')}",
                        f"  Matched Serial Port(s): {', '.join(matched_ports) if matched_ports else '(none)'}",
                        "",
                    ]
                )

        dlg = QDialog(self)
        dlg.setWindowTitle("USB Device Details")
        dlg.resize(940, 680)
        layout = QVBoxLayout(dlg)
        viewer = QTextEdit()
        viewer.setReadOnly(True)
        viewer.setPlainText("\n".join(lines))
        layout.addWidget(viewer, 1)
        btns = QDialogButtonBox(QDialogButtonBox.Close)
        btns.button(QDialogButtonBox.Close).clicked.connect(dlg.close)
        layout.addWidget(btns)
        dlg.exec()

    def _build_wemos_ui(self):
        layout = QVBoxLayout(self.wemos_tab)

        row = QHBoxLayout()
        row.addWidget(QLabel("Serial Port"))
        self.wemos_port = QComboBox()
        self.wemos_detect_btn = QPushButton("Detect")
        self.wemos_detect_btn.clicked.connect(self._detect_wemos_port)
        row.addWidget(self.wemos_port, 1)
        row.addWidget(self.wemos_detect_btn)
        layout.addLayout(row)
        self.wemos_detect_status = QLabel("Not Detected")
        self._set_detect_status(self.wemos_detect_status, "Not Detected", False)
        layout.addWidget(self.wemos_detect_status)

        row = QHBoxLayout()
        row.addWidget(QLabel("Firmware"))
        self.wemos_fw = QComboBox()
        row.addWidget(self.wemos_fw, 1)
        layout.addLayout(row)

        row = QHBoxLayout()
        row.addWidget(QLabel("Baud"))
        self.wemos_baud = QComboBox()
        self.wemos_baud.addItems(["115200", "230400", "460800", "921600"])
        self.wemos_baud.setCurrentText("921600")
        row.addWidget(self.wemos_baud)
        row.addStretch(1)
        layout.addLayout(row)

        row = QHBoxLayout()
        row.addWidget(QLabel("Type"))
        self.wemos_type = QComboBox()
        self.wemos_type.addItems(["Wemos D1 mini"])
        row.addWidget(self.wemos_type)
        self.wemos_preview = QLabel("Wemos preview")
        self.wemos_preview.setFixedSize(150, 100)
        self.wemos_preview.setAlignment(Qt.AlignCenter)
        self.wemos_preview.setWordWrap(True)
        self.wemos_preview.setStyleSheet("border: 1px solid #888; background: #2d2d2d; color: #e8e8e8;")
        row.addWidget(self.wemos_preview)
        row.addStretch(1)
        self.wemos_type.currentTextChanged.connect(self._update_wemos_preview)
        layout.addLayout(row)

        self.wemos_erase = QCheckBox("Erase flash before writing")
        self.wemos_erase.setChecked(True)
        layout.addWidget(self.wemos_erase)

        self.wemos_btn = QPushButton("Flash Wemos")
        self.wemos_btn.clicked.connect(self.flash_wemos)
        layout.addWidget(self.wemos_btn)

        wemos_info_box = QGroupBox("Device Info")
        wemos_info_layout = QVBoxLayout(wemos_info_box)
        self.wemos_info_btn = QPushButton("Read Wemos Info")
        self.wemos_info_btn.clicked.connect(self.read_wemos_info)
        wemos_info_layout.addWidget(self.wemos_info_btn)
        self.wemos_info_note = QLabel(
            "Reads chip/flash/MAC details from the connected ESP device.\n"
            "Firmware file name/version usually cannot be recovered from flash."
        )
        self.wemos_info_note.setWordWrap(True)
        wemos_info_layout.addWidget(self.wemos_info_note)
        layout.addWidget(wemos_info_box)

        self.wemos_hint = QLabel("")
        layout.addWidget(self.wemos_hint)
        layout.addWidget(QLabel("Flash Progress"))
        self.wemos_log = QTextEdit()
        self.wemos_log.setReadOnly(True)
        self.wemos_log.setMinimumHeight(180)
        layout.addWidget(self.wemos_log, 1)
        self._update_wemos_preview()

    def _build_teensy_ui(self):
        layout = QVBoxLayout(self.teensy_tab)

        row = QHBoxLayout()
        row.addWidget(QLabel("Serial Port"))
        self.teensy_port = QComboBox()
        self.teensy_port.setEditable(True)
        self.teensy_detect_btn = QPushButton("Detect")
        self.teensy_detect_btn.clicked.connect(self._detect_teensy_port)
        row.addWidget(self.teensy_port, 1)
        row.addWidget(self.teensy_detect_btn)
        layout.addLayout(row)
        self.teensy_detect_status = QLabel("Not Detected")
        self._set_detect_status(self.teensy_detect_status, "Not Detected", False)
        layout.addWidget(self.teensy_detect_status)

        row = QHBoxLayout()
        row.addWidget(QLabel("Firmware"))
        self.teensy_fw = QComboBox()
        row.addWidget(self.teensy_fw, 1)
        layout.addLayout(row)

        row = QHBoxLayout()
        row.addWidget(QLabel("Type"))
        self.teensy_mcu = QComboBox()
        self.teensy_mcu.addItems(["TEENSY32", "TEENSY40"])
        self.teensy_mcu.setCurrentText("TEENSY40")
        row.addWidget(self.teensy_mcu)
        self.teensy_preview = QLabel("Teensy preview")
        self.teensy_preview.setFixedSize(150, 100)
        self.teensy_preview.setAlignment(Qt.AlignCenter)
        self.teensy_preview.setWordWrap(True)
        self.teensy_preview.setStyleSheet("border: 1px solid #888; background: #2d2d2d; color: #e8e8e8;")
        row.addWidget(self.teensy_preview)
        row.addStretch(1)
        self.teensy_mcu.currentTextChanged.connect(self._update_teensy_preview)
        layout.addLayout(row)

        self.teensy_btn = QPushButton("Flash Teensy")
        self.teensy_btn.clicked.connect(self.flash_teensy)
        layout.addWidget(self.teensy_btn)

        teensy_info_box = QGroupBox("Device Info")
        teensy_info_layout = QVBoxLayout(teensy_info_box)
        self.teensy_info_btn = QPushButton("Read Teensy Info")
        self.teensy_info_btn.clicked.connect(self.read_teensy_info)
        teensy_info_layout.addWidget(self.teensy_info_btn)
        self.teensy_info_note = QLabel(
            "Can detect board USB info (name/vendor/product/serial),\n"
            "but cannot read firmware name/content from Teensy bootloader."
        )
        self.teensy_info_note.setWordWrap(True)
        teensy_info_layout.addWidget(self.teensy_info_note)
        layout.addWidget(teensy_info_box)

        self.teensy_hint = QLabel("")
        layout.addWidget(self.teensy_hint)
        layout.addWidget(QLabel("Flash Progress"))
        self.teensy_log = QTextEdit()
        self.teensy_log.setReadOnly(True)
        self.teensy_log.setMinimumHeight(180)
        layout.addWidget(self.teensy_log, 1)
        self._update_teensy_preview()

    def _find_asset_image(self, candidates):
        for name in candidates:
            p = ASSETS_DIR / name
            if p.exists():
                return p
        return None

    def _find_asset_image_by_keyword(self, keyword: str):
        exts = ("*.png", "*.jpg", "*.jpeg", "*.webp")
        matches = []
        for ext in exts:
            matches.extend(sorted(ASSETS_DIR.glob(ext)))
        key = (keyword or "").lower()
        for p in matches:
            if key in p.name.lower():
                return p
        return None

    def _set_preview_image(self, label: QLabel, image_candidates, fallback_text: str):
        path = self._find_asset_image(image_candidates)
        pix = QPixmap(str(path)) if path else QPixmap()
        if pix.isNull():
            label.setPixmap(QPixmap())
            label.setText(f"{fallback_text}\n(add image in assets/)")
            return
        scaled = pix.scaled(label.width() - 8, label.height() - 8, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        label.setPixmap(scaled)
        label.setText("")

    def _update_wemos_preview(self):
        path = self._find_asset_image(
            ["wemos-board.png", "wemos-board.jpg", "wemos-board.jpeg", "wemos-board.webp", "wemos.png", "wemos.jpg"]
        ) or self._find_asset_image_by_keyword("wemos")
        self._set_preview_image(self.wemos_preview, [path.name] if path else [], "Wemos image")

    def _update_teensy_preview(self):
        image_candidates = ["teensy40-board.png", "teensy40-board.jpg", "teensy40-board.jpeg", "teensy40.png", "teensy40.jpg"]
        if self.teensy_mcu.currentText().strip() == "TEENSY32":
            image_candidates = [
                "teensy32-board.png",
                "teensy32-board.jpg",
                "teensy32-board.jpeg",
                "teensy32.png",
                "teensy32.jpg",
                "teensy40-board.png",
                "teensy40-board.jpg",
            ]
        path = self._find_asset_image(image_candidates) or self._find_asset_image_by_keyword("teensy")
        self._set_preview_image(self.teensy_preview, [path.name] if path else [], "Teensy image")

    def _update_controller_preview(self):
        ctype = self.ctrl_type.currentText().strip()
        if ctype == "TeensyStripController":
            path = self._find_asset_image(
                ["teensy40-board.png", "teensy40-board.jpg", "teensy32-board.png", "teensy32-board.jpg"]
            ) or self._find_asset_image_by_keyword("teensy")
            self._set_preview_image(self.ctrl_preview, [path.name] if path else [], "Teensy controller")
        else:
            path = self._find_asset_image(
                ["wemos-board.png", "wemos-board.jpg", "wemos.png", "wemos.jpg"]
            ) or self._find_asset_image_by_keyword("wemos")
            self._set_preview_image(self.ctrl_preview, [path.name] if path else [], "Wemos controller")

    def _default_sainsmart_channel_names(self, controller_name: str):
        base = controller_name.strip() or "Sainsmart 1"
        return [f"{base}.{idx:02d}" for idx in range(1, 9)]

    def _autofill_sainsmart_channels(self):
        names = self._default_sainsmart_channel_names(self.sain_name.text())
        for idx, field in enumerate(self.sain_channel_names):
            field.setText(names[idx])

    def _detect_sainsmart_serial(self):
        devices = self._collect_usb_devices_by_tokens(["sainsmart", "ftdi", "0x0403", "0x6001"])
        if not devices:
            self.log_queue.put("No FTDI/Sainsmart USB device detected for serial auto-fill.")
            QMessageBox.information(self, "Detect Device", "No device detected.")
            if hasattr(self, "sain_detect_status"):
                self._set_detect_status(self.sain_detect_status, "Not Detected", False)
            return
        dev = devices[0]
        vendor = (dev.get("vendor", "0x0403").split()[0] or "0x0403").strip()
        product = (dev.get("product", "0x6001").split()[0] or "0x6001").strip()
        serial = (dev.get("serial", "12345678") or "12345678").strip()
        if serial.lower() == "unknown":
            serial = "12345678"
        self.sain_serial.setText(f"{vendor}:{product}:{serial}")
        port_number = self._infer_sainsmart_port_number(devices, dev)
        self.sain_id.setValue(port_number)
        self.log_queue.put(
            f"Sainsmart USB detected: SerialNumber={self.sain_serial.text()} | Port Number (Id)={port_number}"
        )
        if hasattr(self, "sain_detect_status"):
            self._set_detect_status(
                self.sain_detect_status,
                f"Detected: {self.sain_serial.text()} (Id {port_number})",
                True,
            )

    def _normalize_usb_id_token(self, token: str):
        txt = str(token or "").strip().lower()
        if not txt or txt == "unknown":
            return ""
        txt = txt.split()[0]
        if txt.startswith("0x"):
            hex_part = txt[2:]
            if hex_part and all(ch in "0123456789abcdef" for ch in hex_part):
                return f"0x{int(hex_part, 16):04x}"
            return txt
        if all(ch in "0123456789abcdef" for ch in txt):
            return f"0x{int(txt, 16):04x}"
        return txt

    def _parse_sainsmart_serial_field(self):
        raw = self.sain_serial.text().strip()
        parts = [p.strip() for p in raw.split(":") if p.strip()]
        vendor = product = serial = ""
        if len(parts) >= 3:
            vendor = self._normalize_usb_id_token(parts[0])
            product = self._normalize_usb_id_token(parts[1])
            serial = ":".join(parts[2:]).strip()
        elif len(parts) == 1:
            serial = parts[0].strip()
        if serial.lower() == "unknown":
            serial = ""
        # Treat placeholder as unset so hardware tests can fall back to detected device serial.
        if raw.lower() == DEFAULT_SAINSMART_SERIAL.lower() or serial == "12345678":
            serial = ""
        return vendor, product, serial

    def _serial_norm(self, serial_value):
        raw = (serial_value or "").strip().lower()
        if not raw:
            return ""
        return re.sub(r"[^a-z0-9]", "", raw)

    def _pyftdi_has_expected_serial(self, vendor_token: str, product_token: str, expected_serial_norm: str):
        if not expected_serial_norm:
            return False
        pv = self._to_pyftdi_id_token(vendor_token or "0x0403") or "0403"
        pp = self._to_pyftdi_id_token(product_token or "0x6001") or "6001"
        urls = self._enumerate_pyftdi_urls(pv, pp)
        for url in urls:
            try:
                core = url.split("://", 1)[1]
                serial_part = core.split("/")[0].split(":")
                if len(serial_part) >= 3:
                    url_serial_norm = self._serial_norm(serial_part[2])
                    if url_serial_norm and url_serial_norm == expected_serial_norm:
                        return True
            except Exception:
                continue
        return False

    def _to_pyftdi_id_token(self, token: str):
        txt = self._normalize_usb_id_token(token)
        if txt.startswith("0x"):
            return txt[2:]
        return txt

    def _usb_id_to_int(self, token: str, default: int):
        txt = self._normalize_usb_id_token(token)
        if txt.startswith("0x"):
            try:
                return int(txt, 16)
            except Exception:
                return default
        try:
            return int(txt, 16)
        except Exception:
            return default

    def _select_sainsmart_usb_device(self, devices):
        expected_vendor, expected_product, expected_serial = self._parse_sainsmart_serial_field()
        expected_id = int(self.sain_id.value())
        expected_serial_norm = self._serial_norm(expected_serial)

        for dev in devices:
            vendor = self._normalize_usb_id_token(dev.get("vendor", ""))
            product = self._normalize_usb_id_token(dev.get("product", ""))
            serial = (dev.get("serial", "") or "").strip()
            serial_norm = self._serial_norm(serial)
            if serial_norm == "unknown":
                serial_norm = ""
            if expected_serial_norm and serial_norm == expected_serial_norm:
                if (not expected_vendor or vendor == expected_vendor) and (
                    not expected_product or product == expected_product
                ):
                    return dev

        for dev in devices:
            if self._infer_sainsmart_port_number(devices, dev) == expected_id:
                return dev

        return devices[0] if devices else None

    def _enumerate_pyftdi_urls(self, expected_vendor_hex: str, expected_product_hex: str):
        urls = []
        if Ftdi is None:
            return urls
        try:
            devs = Ftdi.list_devices("ftdi:///?")
        except Exception as e:
            self.log_queue.put(f"PyFtdi device enumeration failed: {e}")
            return urls

        per_vp_index = {}
        for desc, ifcount in devs:
            vid_hex = f"{int(desc.vid):04x}"
            pid_hex = f"{int(desc.pid):04x}"
            if expected_vendor_hex and vid_hex != expected_vendor_hex:
                continue
            if expected_product_hex and pid_hex != expected_product_hex:
                continue

            key = (vid_hex, pid_hex)
            idx = per_vp_index.get(key, 0)
            per_vp_index[key] = idx + 1
            serial = (desc.sn or "").strip()

            for iface in range(1, int(ifcount) + 1):
                if serial:
                    urls.append(f"ftdi://{vid_hex}:{pid_hex}:{serial}/{iface}")
                urls.append(f"ftdi://{vid_hex}:{pid_hex}:{idx}/{iface}")
                urls.append(f"ftdi://{vid_hex}:{pid_hex}/{iface}")
        # Deduplicate while preserving order.
        seen = set()
        out = []
        for u in urls:
            if u not in seen:
                seen.add(u)
                out.append(u)
        return out

    def _make_sainsmart_pyftdi_url_options(self, dev):
        expected_vendor, expected_product, expected_serial = self._parse_sainsmart_serial_field()
        vendor = expected_vendor or self._normalize_usb_id_token(dev.get("vendor", "")) or "0x0403"
        product = expected_product or self._normalize_usb_id_token(dev.get("product", "")) or "0x6001"
        detected_serial = (dev.get("serial", "") or "").strip()
        if self._serial_norm(detected_serial) == "unknown":
            detected_serial = ""
        pv = self._to_pyftdi_id_token(vendor) or "0403"
        pp = self._to_pyftdi_id_token(product) or "6001"
        urls = []
        if expected_serial:
            urls.append(f"ftdi://{pv}:{pp}:{expected_serial}/1")
        if detected_serial and self._serial_norm(detected_serial) != self._serial_norm(expected_serial):
            urls.append(f"ftdi://{pv}:{pp}:{detected_serial}/1")
        expected_id = int(self.sain_id.value())
        urls.append(f"ftdi://{pv}:{pp}:{expected_id}/1")
        urls.extend(self._enumerate_pyftdi_urls(pv, pp))
        urls.append(f"ftdi://{pv}:{pp}/1")
        seen = set()
        unique = []
        for u in urls:
            if u not in seen:
                seen.add(u)
                unique.append(u)
        return unique

    def _identify_sainsmart_port_id(self):
        self._detect_sainsmart_serial()
        expected_vendor, expected_product, _expected_serial = self._parse_sainsmart_serial_field()
        pv = self._to_pyftdi_id_token(expected_vendor or "0x0403") or "0403"
        pp = self._to_pyftdi_id_token(expected_product or "0x6001") or "6001"
        pyftdi_urls = self._enumerate_pyftdi_urls(pv, pp)
        msg = (
            f"Detected/selected Sainsmart values:\n"
            f"SerialNumber: {self.sain_serial.text().strip()}\n"
            f"Port Number (Id): {self.sain_id.value()}\n"
            f"PyFtdi visible devices: {len(pyftdi_urls)}"
        )
        if pyftdi_urls:
            msg += "\nFirst URL: " + pyftdi_urls[0]
        self.log_queue.put(msg.replace("\n", " | "))
        QMessageBox.information(self, "Identify Port Id", msg)

    def _pulse_sainsmart_output(self, output_port: int):
        port = max(1, min(8, int(output_port)))
        bit = port - 1
        mask = 1 << bit
        burst_count = 3
        burst_total_ms = 5000
        burst_on_ms = 20
        active_low = bool(self.sain_active_low.isChecked())

        devices = self._collect_usb_devices_by_tokens(["sainsmart", "ftdi", "0x0403", "0x6001"])
        if not devices:
            msg = "No FTDI/Sainsmart USB devices detected."
            self.log_queue.put(msg)
            QMessageBox.warning(self, "Sainsmart Output Test", msg)
            return

        if GpioAsyncController is None:
            msg = (
                "FTDI output backend missing (pyftdi).\n"
                "Rebuild required with pyftdi available in the build environment."
            )
            self.log_queue.put(msg.replace("\n", " | "))
            QMessageBox.warning(self, "Sainsmart Output Test", msg)
            return

        dev = self._select_sainsmart_usb_device(devices)
        if not dev:
            msg = "No Sainsmart/FTDI device available to test."
            self.log_queue.put(msg)
            QMessageBox.warning(self, "Sainsmart Output Test", msg)
            return

        expected_vendor, expected_product, expected_serial = self._parse_sainsmart_serial_field()
        vendor_token = expected_vendor or self._normalize_usb_id_token(dev.get("vendor", "")) or "0x0403"
        product_token = expected_product or self._normalize_usb_id_token(dev.get("product", "")) or "0x6001"
        vid = self._usb_id_to_int(vendor_token, 0x0403)
        pid = self._usb_id_to_int(product_token, 0x6001)
        inferred_id = self._infer_sainsmart_port_number(devices, dev)

        # Isolate the selected output: only one pin is driven, others stay input/high-Z.
        direction_mask = mask
        idle_value = mask if active_low else 0x00
        active_value = 0x00 if active_low else mask
        urls = self._make_sainsmart_pyftdi_url_options(dev)

        direct_serial_candidates = []
        detected_serial = (dev.get("serial", "") or "").strip()
        if self._serial_norm(detected_serial) == "unknown":
            detected_serial = ""
        for s in (expected_serial, detected_serial):
            sn = (s or "").strip()
            if sn and sn not in direct_serial_candidates:
                direct_serial_candidates.append(sn)
        # Pull serials from PyFtdi in case OS USB enumeration does not report it reliably.
        if Ftdi is not None:
            try:
                for desc, _ifcount in Ftdi.find_all([(vid, pid)], nocache=True):
                    sn = (desc.sn or "").strip()
                    if sn and sn not in direct_serial_candidates:
                        direct_serial_candidates.append(sn)
            except Exception as e:
                self.log_queue.put(f"PyFtdi direct enumerate failed: {e}")
        direct_index_candidates = []
        for idx in (int(self.sain_id.value()), int(inferred_id), 0):
            if idx not in direct_index_candidates and 0 <= idx <= 255:
                direct_index_candidates.append(idx)

        self.log_queue.put(
            f"Testing Sainsmart output port {port} with burst={burst_count}, total={burst_total_ms}ms "
            f"(active_low={'yes' if active_low else 'no'})"
        )
        self.log_queue.put(f"Target device: {dev.get('path', 'Unknown')}")
        self.log_queue.put(f"GPIO isolate mode: direction_mask=0x{direction_mask:02x}")
        self.log_queue.put(
            f"Direct FTDI tries: vid=0x{vid:04x} pid=0x{pid:04x} serials={direct_serial_candidates or ['(none)']} "
            f"indices={direct_index_candidates}"
        )
        self.log_queue.put("FTDI URL try order: " + " | ".join(urls))

        pv = self._to_pyftdi_id_token(vendor_token)
        pp = self._to_pyftdi_id_token(product_token)
        pyftdi_urls = self._enumerate_pyftdi_urls(pv or "0403", pp or "6001")
        self.log_queue.put(f"PyFtdi visible URL count: {len(pyftdi_urls)}")
        if not pyftdi_urls:
            msg = (
                f"FAILED: Could not pulse port {port}.\n"
                "PyFtdi cannot see any FTDI device on USB.\n\n"
                "Tips:\n"
                "- Close apps that may lock the FTDI device.\n"
                "- Unplug/replug the Sainsmart board.\n"
                "- Click Detect FTDI USB (Serial + Id) and verify your board is found."
            )
            self.log_queue.put("Sainsmart output test failed: PyFtdi sees 0 devices.")
            QMessageBox.warning(self, "Sainsmart Output Test", msg)
            return

        QMessageBox.information(
            self,
            "Sainsmart Output Test",
            f'Testing port on port "{port}" sending 3 pulses over 5 seconds.\n'
            "Safety mode: immediate-release pulse (no hold).",
        )

        pulse_started = False

        def _send_burst(write_fn, pre_pulse_fn=None, release_fn=None):
            nonlocal pulse_started
            on_s = burst_on_ms / 1000.0
            if burst_count > 1:
                total_gap_ms = max(0, burst_total_ms - (burst_count * burst_on_ms))
                gap_s = (total_gap_ms / (burst_count - 1)) / 1000.0
            else:
                gap_s = 0.0
            if release_fn is not None:
                release_fn()
            else:
                write_fn(idle_value)
            for i in range(burst_count):
                if pre_pulse_fn is not None:
                    pre_pulse_fn()
                write_fn(active_value)
                pulse_started = True
                time.sleep(on_s)
                write_fn(idle_value)
                if release_fn is not None:
                    release_fn()
                if i < burst_count - 1:
                    time.sleep(gap_s)
            # Always end released/off.
            if release_fn is not None:
                release_fn()
            else:
                write_fn(idle_value)

        # Primary path: bypass URL parser and open FTDI directly by serial/index.
        last_error = None
        for serial in direct_serial_candidates:
            ftdi = None
            try:
                ftdi = Ftdi()
                ftdi.open_bitbang(
                    vid,
                    pid,
                    serial=serial,
                    interface=1,
                    direction=direction_mask,
                    baudrate=1000,
                    sync=False,
                )
                _send_burst(
                    lambda v: ftdi.write_data(bytes([v])),
                    pre_pulse_fn=lambda: ftdi.set_bitmode(direction_mask, Ftdi.BitMode.BITBANG),
                    release_fn=lambda: ftdi.set_bitmode(0, Ftdi.BitMode.RESET),
                )
                self.log_queue.put(f"PASS: Port {port} burst sent. (direct serial={serial})")
                return
            except Exception as e:
                last_error = e
                self.log_queue.put(f"FTDI direct serial failed: {serial} | {e}")
                if pulse_started:
                    self.log_queue.put("Output started before error; stopping retries to avoid extra pulses.")
                    break
            finally:
                if ftdi is not None:
                    try:
                        ftdi.write_data(bytes([idle_value]))
                    except Exception:
                        pass
                    try:
                        ftdi.close()
                    except Exception:
                        pass
        if pulse_started:
            return

        for idx in direct_index_candidates:
            ftdi = None
            try:
                ftdi = Ftdi()
                ftdi.open_bitbang(
                    vid,
                    pid,
                    index=idx,
                    interface=1,
                    direction=direction_mask,
                    baudrate=1000,
                    sync=False,
                )
                _send_burst(
                    lambda v: ftdi.write_data(bytes([v])),
                    pre_pulse_fn=lambda: ftdi.set_bitmode(direction_mask, Ftdi.BitMode.BITBANG),
                    release_fn=lambda: ftdi.set_bitmode(0, Ftdi.BitMode.RESET),
                )
                self.log_queue.put(f"PASS: Port {port} burst sent. (direct index={idx})")
                return
            except Exception as e:
                last_error = e
                self.log_queue.put(f"FTDI direct index failed: {idx} | {e}")
                if pulse_started:
                    self.log_queue.put("Output started before error; stopping retries to avoid extra pulses.")
                    break
            finally:
                if ftdi is not None:
                    try:
                        ftdi.write_data(bytes([idle_value]))
                    except Exception:
                        pass
                    try:
                        ftdi.close()
                    except Exception:
                        pass
        if pulse_started:
            return

        # Fallback path: URL-based open.
        last_error = None
        for url in urls:
            try:
                gpio = GpioAsyncController()
                gpio.configure(url, direction=direction_mask, initial=idle_value, frequency=1000)
                try:
                    _send_burst(
                        gpio.write,
                        pre_pulse_fn=lambda: gpio.ftdi.set_bitmode(direction_mask, Ftdi.BitMode.BITBANG),
                        release_fn=lambda: gpio.ftdi.set_bitmode(0, Ftdi.BitMode.RESET),
                    )
                finally:
                    gpio.close()
                self.log_queue.put(f"PASS: Port {port} burst sent. (url fallback)")
                return
            except Exception as e:
                last_error = e
                self.log_queue.put(f"FTDI URL failed: {url} | {e}")
                if pulse_started:
                    self.log_queue.put("Output started before error; stopping retries to avoid extra pulses.")
                    break

        if last_error is not None:
            msg = (
                f"FAILED: Could not pulse port {port}.\n"
                f"{last_error}\n\n"
                "Tips:\n"
                "- Confirm board is FT245/FTDI based and connected.\n"
                "- Verify SerialNumber/Id in Sainsmart tab.\n"
                "- If backend error mentions USB backend, install libusb."
            )
            self.log_queue.put(f"Sainsmart output test failed on port {port}: {last_error}")
            QMessageBox.warning(self, "Sainsmart Output Test", msg)

    def _test_sainsmart_output_port(self, port: int):
        self._pulse_sainsmart_output(port)

    def _test_sainsmart_port(self):
        devices = self._collect_usb_devices_by_tokens(["sainsmart", "ftdi", "0x0403", "0x6001"])
        if not devices:
            msg = "No FTDI/Sainsmart USB devices detected."
            self.log_queue.put(msg)
            QMessageBox.warning(self, "Sainsmart Port Test", msg)
            return

        expected_vendor, expected_product, expected_serial = self._parse_sainsmart_serial_field()
        expected_serial_norm = self._serial_norm(expected_serial)
        expected_id = int(self.sain_id.value())
        pyftdi_serial_seen = self._pyftdi_has_expected_serial(expected_vendor, expected_product, expected_serial_norm)

        exact = []
        serial_matches = []
        id_matches = []
        details = []
        for dev in devices:
            vendor = self._normalize_usb_id_token(dev.get("vendor", ""))
            product = self._normalize_usb_id_token(dev.get("product", ""))
            serial = (dev.get("serial", "") or "").strip()
            serial_norm = self._serial_norm(serial)
            if serial_norm == "unknown":
                serial_norm = ""
            inferred_id = self._infer_sainsmart_port_number(devices, dev)
            details.append(
                f"Id={inferred_id} | SerialNumber={vendor}:{product}:{serial or '(unknown)'} | Path={dev.get('path', 'Unknown')}"
            )

            same_serial = True
            if expected_vendor and vendor != expected_vendor:
                same_serial = False
            if expected_product and product != expected_product:
                same_serial = False
            if expected_serial_norm and serial_norm != expected_serial_norm:
                same_serial = False
                # OS USB enumeration can omit serial while PyFtdi still reports it.
                if not serial_norm and pyftdi_serial_seen:
                    same_serial = True

            same_id = inferred_id == expected_id
            if same_serial:
                serial_matches.append((dev, inferred_id))
            if same_id:
                id_matches.append((dev, inferred_id))
            if same_serial and same_id:
                exact.append((dev, inferred_id))

        if exact:
            dev, inferred_id = exact[0]
            msg = (
                "PASS: Sainsmart device matched.\n"
                f"Port Number (Id): {inferred_id}\n"
                f"Path: {dev.get('path', 'Unknown')}"
            )
            self.log_queue.put(msg.replace("\n", " | "))
            QMessageBox.information(self, "Sainsmart Port Test", msg)
            return

        if serial_matches:
            found_ids = ", ".join(str(i) for _d, i in serial_matches)
            msg = (
                "SerialNumber matched, but Port Number (Id) does not match.\n"
                f"Configured Id: {expected_id}\n"
                f"Detected Id(s) for this SerialNumber: {found_ids}\n\n"
                "Tip: click 'Detect FTDI USB (Serial + Id)' to auto-fill."
            )
            self.log_queue.put(msg.replace("\n", " | "))
            QMessageBox.warning(self, "Sainsmart Port Test", msg)
            return

        if id_matches:
            msg = (
                "Port Number (Id) matched a device, but SerialNumber does not match.\n"
                f"Configured Id: {expected_id}\n"
                f"Configured SerialNumber: {self.sain_serial.text().strip() or '(empty)'}\n\n"
                "Tip: click 'Detect FTDI USB (Serial + Id)' to auto-fill."
            )
            self.log_queue.put(msg.replace("\n", " | "))
            QMessageBox.warning(self, "Sainsmart Port Test", msg)
            return

        msg = (
            "FAIL: No detected FTDI device matches current SerialNumber and Port Number (Id).\n\n"
            "Detected devices:\n- "
            + "\n- ".join(details)
        )
        self.log_queue.put("Sainsmart port test failed. No matching FTDI device.")
        QMessageBox.warning(self, "Sainsmart Port Test", msg)

    def _infer_sainsmart_port_number(self, devices, selected_device):
        if not devices:
            return 0
        selected_serial = (selected_device.get("serial", "") or "").strip().lower()
        valid_serials = []
        for item in devices:
            s = (item.get("serial", "") or "").strip().lower()
            if s and s != "unknown":
                valid_serials.append(s)
        if selected_serial and selected_serial != "unknown" and valid_serials:
            ordered_serials = sorted(dict.fromkeys(valid_serials))
            if selected_serial in ordered_serials:
                return max(0, min(255, ordered_serials.index(selected_serial)))
        try:
            return max(0, min(255, devices.index(selected_device)))
        except ValueError:
            return 0

    def _build_sainsmart_ui(self):
        layout = QVBoxLayout(self.sainsmart_tab)

        controller_box = QGroupBox("Sainsmart Controller (cabinet.xml)")
        controller_box_layout = QHBoxLayout(controller_box)
        controller_box_layout.setSpacing(16)

        self.sainsmart_preview = QLabel()
        self.sainsmart_preview.setFixedSize(300, 260)
        self.sainsmart_preview.setAlignment(Qt.AlignCenter)
        self.sainsmart_preview.setWordWrap(True)
        self.sainsmart_preview.setStyleSheet("border: 3px solid #f2b400; background: #2d2d2d; color: #e8e8e8;")
        s_path = self._find_asset_image([
            "Sainsmart.jpg",
            "sainsmart.jpg",
            "Sainsmart.png",
            "sainsmart.png",
        ]) or self._find_asset_image_by_keyword("sainsmart")
        self._set_preview_image(self.sainsmart_preview, [s_path.name] if s_path else [], "Sainsmart image")
        controller_box_layout.addWidget(self.sainsmart_preview, 0, Qt.AlignTop)

        form_wrap = QWidget()
        controller_form = QFormLayout(form_wrap)
        self.sain_enabled = QCheckBox("Include Sainsmart controller and 8 toy outputs in cabinet.xml")
        self.sain_enabled.setChecked(True)
        self.sain_name = QLineEdit("Sainsmart 1")
        self.sain_serial = QLineEdit(DEFAULT_SAINSMART_SERIAL)
        self.sain_id = QSpinBox()
        self.sain_id.setRange(0, 255)
        self.sain_id.setValue(0)
        self.sain_ledwiz = QSpinBox()
        self.sain_ledwiz.setRange(1, 999)
        self.sain_ledwiz.setValue(40)
        self.sain_detect_btn = QPushButton("Detect FTDI USB (Serial + Id)")
        self.sain_detect_btn.clicked.connect(self._detect_sainsmart_serial)
        self.sain_detect_status = QLabel("Not Detected")
        self._set_detect_status(self.sain_detect_status, "Not Detected", False)
        self.sain_save_state_btn = QPushButton("Save Sainsmart State (Memory)")
        self.sain_save_state_btn.clicked.connect(self._save_sainsmart_state)
        self.sain_active_low = QCheckBox("Active-low outputs")
        self.sain_active_low.setChecked(True)

        output_test_row = QWidget()
        output_test_layout = QHBoxLayout(output_test_row)
        output_test_layout.setContentsMargins(0, 0, 0, 0)
        output_test_layout.setSpacing(4)
        for port_num in range(1, 9):
            pbtn = QPushButton(f"Port {port_num}")
            pbtn.setToolTip(f"Send 5x quick test pulse on output port {port_num}")
            pbtn.clicked.connect(lambda _checked=False, n=port_num: self._test_sainsmart_output_port(n))
            output_test_layout.addWidget(pbtn)

        controller_form.addRow("", self.sain_enabled)
        controller_form.addRow("Controller Name", self.sain_name)
        controller_form.addRow("SerialNumber", self.sain_serial)
        controller_form.addRow("Port Number (Id)", self.sain_id)
        controller_form.addRow("LedWizNumber", self.sain_ledwiz)
        controller_form.addRow("", self.sain_active_low)
        controller_form.addRow("", self.sain_detect_btn)
        controller_form.addRow("", self.sain_detect_status)
        controller_form.addRow("Port Test", output_test_row)
        controller_form.addRow("", self.sain_save_state_btn)

        controller_box_layout.addWidget(form_wrap, 1)
        layout.addWidget(controller_box)

        channels_box = QGroupBox("8 Channel Toy Output Names")
        channels_form = QFormLayout(channels_box)
        self.sain_channel_names = []
        defaults = self._default_sainsmart_channel_names(self.sain_name.text())
        for idx in range(8):
            field = QLineEdit(defaults[idx])
            self.sain_channel_names.append(field)
            channels_form.addRow(f"Channel {idx + 1:02d}", field)
        layout.addWidget(channels_box)

        note = QLabel(
            "This writes FT245RBitbangController plus a LedWizEquivalent block\n"
            "with 8 outputs mapped to the channel toy names above,\n"
            "including the Sainsmart Port Number into FT245 <Id>."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addStretch(1)

    def _build_config_ui(self):
        tab_layout = QVBoxLayout(self.config_tab)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        tab_layout.addWidget(scroll)
        container = QWidget()
        scroll.setWidget(container)

        outer = QVBoxLayout(container)

        cabinet_box = QGroupBox("Cabinet")
        cabinet_form = QFormLayout(cabinet_box)
        self.cfg_name = QLineEdit("My Cabinet")
        self.cfg_ledwiz_number = QSpinBox()
        self.cfg_ledwiz_number.setRange(1, 999)
        self.cfg_ledwiz_number.setValue(30)
        ledwiz_row = QWidget()
        ledwiz_layout = QHBoxLayout(ledwiz_row)
        ledwiz_layout.setContentsMargins(0, 0, 0, 0)
        ledwiz_layout.setSpacing(8)
        ledwiz_layout.addWidget(self.cfg_ledwiz_number)
        ledwiz_layout.addWidget(QLabel("(This is a default value)"))
        ledwiz_layout.addStretch(1)
        cabinet_form.addRow("Cabinet Name", self.cfg_name)
        cabinet_form.addRow("LedWiz Number", ledwiz_row)
        outer.addWidget(cabinet_box)

        editors_row = QHBoxLayout()
        outer.addLayout(editors_row, 1)

        controllers_box = QGroupBox("Output Controllers")
        controllers_layout = QVBoxLayout(controllers_box)
        self.ctrl_list = QListWidget()
        self.ctrl_list.currentRowChanged.connect(self._load_selected_controller)
        ctrl_line_h = self.ctrl_list.fontMetrics().lineSpacing()
        self.ctrl_list.setMinimumHeight(ctrl_line_h * 5 + 18)
        self.ctrl_list.setMaximumHeight(ctrl_line_h * 5 + 18)
        controllers_layout.addWidget(self.ctrl_list)

        ctrl_form = QFormLayout()
        self.ctrl_name = QLineEdit()
        self.ctrl_type = QComboBox()
        self.ctrl_type.addItems(
            [
                "WemosD1MPStripController",
                "TeensyStripController",
            ]
        )
        self.ctrl_type.currentTextChanged.connect(self._update_controller_preview)
        self.ctrl_wemos_output_mode = QComboBox()
        self.ctrl_wemos_output_mode.addItem("1-8 (Default)", "one_based")
        self.ctrl_wemos_output_mode.addItem("0-7 (Legacy Firmware)", "zero_based")
        self.ctrl_port = QComboBox()
        self.ctrl_port.setEditable(True)
        self.ctrl_port.setCurrentText(default_controller_port())
        self.ctrl_detect_btn = QPushButton("Detect")
        self.ctrl_detect_btn.clicked.connect(self._detect_controller_port)
        ctrl_port_row = QWidget()
        ctrl_port_layout = QHBoxLayout(ctrl_port_row)
        ctrl_port_layout.setContentsMargins(0, 0, 0, 0)
        ctrl_port_layout.addWidget(self.ctrl_port, 1)
        ctrl_port_layout.addWidget(self.ctrl_detect_btn)
        self.ctrl_baud = QSpinBox()
        self.ctrl_baud.setRange(1200, 4000000)
        self.ctrl_baud.setValue(2000000)
        self.ctrl_timeout = QSpinBox()
        self.ctrl_timeout.setRange(0, 100000)
        self.ctrl_timeout.setValue(300)
        self.ctrl_open_wait = QSpinBox()
        self.ctrl_open_wait.setRange(0, 100000)
        self.ctrl_open_wait.setValue(300)
        self.ctrl_hs_start_wait = QSpinBox()
        self.ctrl_hs_start_wait.setRange(0, 100000)
        self.ctrl_hs_start_wait.setValue(100)
        self.ctrl_hs_end_wait = QSpinBox()
        self.ctrl_hs_end_wait.setRange(0, 100000)
        self.ctrl_hs_end_wait.setValue(100)
        self.ctrl_dtr_enable = QCheckBox("ComPortDtrEnable")
        self.ctrl_dtr_enable.setChecked(True)
        self.ctrl_send_len = QCheckBox("SendPerLedstripLength")
        self.ctrl_send_len.setChecked(True)
        self.ctrl_use_compression = QCheckBox("UseCompression")
        self.ctrl_use_compression.setChecked(False)
        self.ctrl_test_on_connect = QCheckBox("Test on connect (RGB display on startup)")
        self.ctrl_test_on_connect.setChecked(False)

        ctrl_type_row = QWidget()
        ctrl_type_layout = QHBoxLayout(ctrl_type_row)
        ctrl_type_layout.setContentsMargins(0, 0, 0, 0)
        ctrl_type_layout.setSpacing(8)
        ctrl_type_layout.addWidget(self.ctrl_type, 1)
        self.ctrl_preview = QLabel("Controller image")
        self.ctrl_preview.setFixedSize(180, 110)
        self.ctrl_preview.setAlignment(Qt.AlignCenter)
        self.ctrl_preview.setWordWrap(True)
        self.ctrl_preview.setStyleSheet("border: 1px solid #d4a000; background: #2d2d2d; color: #e8e8e8;")
        ctrl_type_layout.addWidget(self.ctrl_preview)
        ctrl_form.addRow("Name", self.ctrl_name)
        ctrl_form.addRow("Type", ctrl_type_row)
        ctrl_form.addRow("Wemos Output Mode", self.ctrl_wemos_output_mode)
        ctrl_form.addRow("Serial Port", ctrl_port_row)
        ctrl_form.addRow("Baud", self.ctrl_baud)
        ctrl_form.addRow("Timeout (ms)", self.ctrl_timeout)
        ctrl_form.addRow("Open Wait (ms)", self.ctrl_open_wait)
        ctrl_form.addRow("Handshake Start (ms)", self.ctrl_hs_start_wait)
        ctrl_form.addRow("Handshake End (ms)", self.ctrl_hs_end_wait)
        ctrl_form.addRow("", self.ctrl_dtr_enable)
        ctrl_form.addRow("", self.ctrl_send_len)
        ctrl_form.addRow("", self.ctrl_use_compression)
        ctrl_form.addRow("", self.ctrl_test_on_connect)
        controllers_layout.addLayout(ctrl_form)

        ctrl_btn_row = QHBoxLayout()
        ctrl_add_btn = QPushButton("Add Controller")
        ctrl_upd_btn = QPushButton("Update Controller")
        ctrl_del_btn = QPushButton("Remove Controller")
        ctrl_add_btn.clicked.connect(self._add_controller)
        ctrl_upd_btn.clicked.connect(self._update_controller)
        ctrl_del_btn.clicked.connect(self._remove_controller)
        ctrl_btn_row.addWidget(ctrl_add_btn)
        ctrl_btn_row.addWidget(ctrl_upd_btn)
        ctrl_btn_row.addWidget(ctrl_del_btn)
        controllers_layout.addLayout(ctrl_btn_row)
        editors_row.addWidget(controllers_box, 1)
        self._update_controller_preview()

        strips_box = QGroupBox("LED Strips (Toys/LedStrip)")
        strips_layout = QVBoxLayout(strips_box)
        self.strip_list = QListWidget()
        self.strip_list.currentRowChanged.connect(self._load_selected_strip)
        strip_line_h = self.strip_list.fontMetrics().lineSpacing()
        self.strip_list.setMinimumHeight(strip_line_h * 12 + 20)
        self.strip_list.setMaximumHeight(strip_line_h * 12 + 20)
        strips_layout.addWidget(self.strip_list)

        strip_form = QFormLayout()
        self.strip_name = QLineEdit("Left")
        self.strip_width = QSpinBox()
        self.strip_width.setRange(1, 10000)
        self.strip_width.setValue(1)
        self.strip_height = QSpinBox()
        self.strip_height.setRange(1, 10000)
        self.strip_height.setValue(144)
        self.strip_arrangement = QComboBox()
        self.strip_arrangement.addItems(
            [
                "LeftRightTopDown",
                "LeftRightBottomUp",
                "RightLeftTopDown",
                "RightLeftBottomUp",
                "TopDownLeftRight",
                "TopDownRightLeft",
                "BottomUpLeftRight",
                "BottomUpRightLeft",
                "LeftRightAlternateTopDown",
                "LeftRightAlternateBottomUp",
                "RightLeftAlternateTopDown",
                "RightLeftAlternateBottomUp",
                "TopDownAlternateLeftRight",
                "TopDownAlternateRightLeft",
                "BottomUpAlternateLeftRight",
                "BottomUpAlternateRightLeft",
            ]
        )
        self.strip_arrangement_help_btn = QPushButton("Help")
        self.strip_arrangement_help_btn.clicked.connect(self._show_arrangement_help)
        arrangement_row = QWidget()
        arrangement_layout = QHBoxLayout(arrangement_row)
        arrangement_layout.setContentsMargins(0, 0, 0, 0)
        arrangement_layout.addWidget(self.strip_arrangement, 1)
        arrangement_layout.addWidget(self.strip_arrangement_help_btn)
        self.strip_color_order = QComboBox()
        self.strip_color_order.addItems(["RGB", "GRB", "BRG", "RBG", "BGR", "GBR"])
        self.strip_first_led = QSpinBox()
        self.strip_first_led.setRange(1, 100000)
        self.strip_first_led.setValue(1)
        self.strip_first_led.setReadOnly(True)
        self.strip_first_led.setButtonSymbols(QSpinBox.NoButtons)
        self.strip_curve = QLineEdit("SwissLizardsLedCurve")
        self.strip_curve.setMinimumWidth(280)
        self.strip_brightness = QSpinBox()
        self.strip_brightness.setRange(0, 255)
        self.strip_brightness.setValue(100)
        self.strip_output_controller = QComboBox()
        self.strip_output_controller.setEditable(True)
        self.strip_output_input = QComboBox()
        for output_num, pin_name in WEMOS_OUTPUT_PIN_MAP:
            self.strip_output_input.addItem(f"{output_num} ({pin_name})", output_num)

        strip_form.addRow("Name", self.strip_name)
        strip_form.addRow("Width", self.strip_width)
        strip_form.addRow("Height", self.strip_height)
        strip_form.addRow("Arrangement", arrangement_row)
        strip_form.addRow("Color Order", self.strip_color_order)
        strip_form.addRow("First Led Number", self.strip_first_led)
        strip_form.addRow("Fading Curve", self.strip_curve)
        strip_form.addRow("Brightness", self.strip_brightness)
        strip_form.addRow("Output Controller Name", self.strip_output_controller)
        strip_form.addRow("Output Input", self.strip_output_input)
        strips_layout.addLayout(strip_form)

        strip_btn_row = QHBoxLayout()
        strip_add_btn = QPushButton("Add Strip")
        strip_upd_btn = QPushButton("Update Strip Info")
        strip_up_btn = QPushButton("Move Strip Up")
        strip_down_btn = QPushButton("Move Strip Down")
        strip_del_btn = QPushButton("Remove Strip")
        strip_live_btn = QPushButton("Live Preview")
        strip_test_btn = QPushButton("Preview Direction")
        strip_port_test_btn = QPushButton("Pulse Output Port (3x)")
        strip_wemos_diag_btn = QPushButton("Wemos Port Diag")
        strip_add_btn.clicked.connect(self._add_strip)
        strip_upd_btn.clicked.connect(self._update_strip)
        strip_up_btn.clicked.connect(self._move_strip_up)
        strip_down_btn.clicked.connect(self._move_strip_down)
        strip_del_btn.clicked.connect(self._remove_strip)
        strip_live_btn.clicked.connect(self._live_preview_selected_strip_direction)
        strip_test_btn.clicked.connect(self._preview_selected_strip_direction)
        strip_port_test_btn.clicked.connect(self._pulse_selected_strip_output_port)
        strip_wemos_diag_btn.clicked.connect(self._diagnose_wemos_port_protocol)
        strip_btn_row.addWidget(strip_add_btn)
        strip_btn_row.addWidget(strip_upd_btn)
        strip_btn_row.addWidget(strip_up_btn)
        strip_btn_row.addWidget(strip_down_btn)
        strip_btn_row.addWidget(strip_del_btn)
        preview_btn_col = QVBoxLayout()
        preview_btn_col.setContentsMargins(0, 0, 0, 0)
        preview_btn_col.setSpacing(4)
        preview_btn_col.addWidget(strip_live_btn)
        preview_btn_col.addWidget(strip_test_btn)
        preview_btn_col.addWidget(strip_port_test_btn)
        preview_btn_col.addWidget(strip_wemos_diag_btn)
        strip_btn_row.addLayout(preview_btn_col)
        strips_layout.addLayout(strip_btn_row)
        editors_row.addWidget(strips_box, 1)

        preview_box = QGroupBox("cabinet.xml Preview")
        preview_layout = QVBoxLayout(preview_box)
        action_row = QHBoxLayout()
        gen_btn = QPushButton("Preview XML")
        save_btn = QPushButton("Save cabinet.xml")
        load_btn = QPushButton("Load cabinet.xml")
        import_sain_btn = QPushButton("Import Sainsmart Settings")
        save_global_btn = QPushButton("Export GlobalConfig_B2SServer.xml")
        save_global_btn.setFixedHeight(28)
        save_global_btn.setMaximumWidth(250)
        gen_btn.clicked.connect(self._preview_xml_popup)
        save_btn.clicked.connect(self._save_config)
        load_btn.clicked.connect(self._load_config)
        import_sain_btn.clicked.connect(self._import_sainsmart_state)
        save_global_btn.clicked.connect(self._save_global_config)
        action_row.addWidget(gen_btn)
        action_row.addWidget(save_btn)
        action_row.addWidget(load_btn)
        action_row.addWidget(import_sain_btn)
        action_row.addWidget(save_global_btn)
        action_row.addStretch(1)
        preview_layout.addLayout(action_row)

        self.summary = QTextEdit()
        self.summary.setReadOnly(True)
        self.summary.setMinimumHeight(120)
        preview_layout.addWidget(self.summary)
        outer.addWidget(preview_box, 1)

    def refresh_all(self):
        ports = serial_ports()
        esptool = preferred_esptool_cmd()
        teensy = preferred_teensy_cli()

        self.wemos_port.clear()
        self.wemos_port.addItems(ports)
        if ports:
            w_port = self._best_serial_port(ports)
            self.wemos_port.setCurrentText(w_port)
            if hasattr(self, "wemos_detect_status"):
                self._set_detect_status(self.wemos_detect_status, f"Detected: {w_port}", True)
        else:
            if hasattr(self, "wemos_detect_status"):
                self._set_detect_status(self.wemos_detect_status, "Not Detected", False)

        current_ctrl_port = self.ctrl_port.currentText().strip()
        self.ctrl_port.clear()
        self.ctrl_port.addItems(ports)
        if current_ctrl_port:
            self.ctrl_port.setCurrentText(current_ctrl_port)
        elif ports:
            self.ctrl_port.setCurrentText(self._best_serial_port(ports))
        else:
            self.ctrl_port.setCurrentText(default_controller_port())
        if hasattr(self, "teensy_port"):
            self.teensy_port.clear()
            self.teensy_port.addItems(ports)
            if ports:
                t_port = self._best_serial_port(ports)
                self.teensy_port.setCurrentText(t_port)
                if hasattr(self, "teensy_detect_status"):
                    self._set_detect_status(self.teensy_detect_status, f"Detected: {t_port}", True)
            else:
                if hasattr(self, "teensy_detect_status"):
                    self._set_detect_status(self.teensy_detect_status, "Not Detected", False)

        wemos_fw = sorted(p.name for p in WEMOS_DIR.glob("*.bin"))
        self.wemos_fw.clear()
        self.wemos_fw.addItems(wemos_fw)

        teensy_fw = sorted(p.name for p in TEENSY_DIR.glob("*.hex"))
        self.teensy_fw.clear()
        self.teensy_fw.addItems(teensy_fw)
        if teensy_fw:
            self._autodetect_mcu(teensy_fw[0])

        # Keep UI clean: do not show missing-tool warnings in-page.
        self.wemos_hint.setText("")
        self.teensy_hint.setText("")

        self.wemos_btn.setEnabled(bool(esptool and ports))
        self.teensy_btn.setEnabled(bool(teensy and self.teensy_fw.count() > 0))
        self.wemos_info_btn.setEnabled(bool(esptool and ports))
        self.teensy_info_btn.setEnabled(True)

    def _autodetect_mcu(self, fw_name: str):
        up = fw_name.upper()
        if "TEENSY32" in up:
            self.teensy_mcu.setCurrentText("TEENSY32")
        elif "TEENSY40" in up:
            self.teensy_mcu.setCurrentText("TEENSY40")

    def _set_busy(self, busy: bool):
        self.wemos_btn.setEnabled(not busy)
        self.teensy_btn.setEnabled(not busy)
        if hasattr(self, "wemos_info_btn"):
            self.wemos_info_btn.setEnabled(not busy)
        if hasattr(self, "teensy_info_btn"):
            self.teensy_info_btn.setEnabled(not busy)

    def _drain_log_queue(self):
        changed = False
        while True:
            try:
                line = self.log_queue.get_nowait()
            except queue.Empty:
                break
            self.log.append(line.rstrip("\n"))
            if self.active_flash_target == "wemos" and hasattr(self, "wemos_log"):
                self.wemos_log.append(line.rstrip("\n"))
            if self.active_flash_target == "teensy" and hasattr(self, "teensy_log"):
                self.teensy_log.append(line.rstrip("\n"))
            changed = True
        if changed:
            self.log.ensureCursorVisible()
            if self.active_flash_target == "wemos" and hasattr(self, "wemos_log"):
                self.wemos_log.ensureCursorVisible()
            if self.active_flash_target == "teensy" and hasattr(self, "teensy_log"):
                self.teensy_log.ensureCursorVisible()

    def _run_cmd(self, cmd):
        self.log_queue.put("$ " + " ".join(cmd))
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        for line in proc.stdout:
            self.log_queue.put(line.rstrip("\n"))
        rc = proc.wait()
        self.log_queue.put("OK" if rc == 0 else f"FAILED (exit {rc})")
        self.log_queue.put("")
        return rc

    def _run_esptool(self, args):
        self.log_queue.put("$ esptool " + " ".join(args))
        try:
            import esptool
        except Exception as e:
            self.log_queue.put(f"FAILED (embedded esptool import error: {e})")
            self.log_queue.put("")
            return 1

        buf = io.StringIO()
        rc = 0
        try:
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                try:
                    esptool.main(args)
                except SystemExit as se:
                    rc = int(se.code) if isinstance(se.code, int) else 0
        except Exception as e:
            rc = 1
            buf.write(str(e) + "\n")

        out = buf.getvalue().strip()
        if out:
            for line in out.splitlines():
                self.log_queue.put(line)
        self.log_queue.put("OK" if rc == 0 else f"FAILED (exit {rc})")
        self.log_queue.put("")
        return rc

    def _capture_esptool(self, args):
        try:
            import esptool
        except Exception as e:
            return 1, str(e)
        buf = io.StringIO()
        rc = 0
        try:
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                try:
                    esptool.main(args)
                except SystemExit as se:
                    rc = int(se.code) if isinstance(se.code, int) else 0
        except Exception as e:
            rc = 1
            buf.write(str(e) + "\n")
        return rc, buf.getvalue().strip()

    def _capture_cmd(self, cmd):
        try:
            out = subprocess.check_output(cmd, text=True, stderr=subprocess.STDOUT)
            return 0, (out or "").strip()
        except subprocess.CalledProcessError as e:
            return e.returncode, (e.output or "").strip()
        except Exception as e:
            return -1, str(e)

    def _guess_esp_model(self, chip_text: str, flash_text: str):
        chip_low = (chip_text or "").lower()
        flash = (flash_text or "").strip()
        if "esp8266" in chip_low:
            if flash:
                return f"ESP8266 board (likely Wemos D1 mini/NodeMCU class, flash {flash})"
            return "ESP8266 board (likely Wemos D1 mini/NodeMCU class)"
        if "esp32-s3" in chip_low:
            return "ESP32-S3 board (not classic Wemos D1 mini)"
        if "esp32-s2" in chip_low:
            return "ESP32-S2 board (not classic Wemos D1 mini)"
        if "esp32-c3" in chip_low:
            return "ESP32-C3 board (not classic Wemos D1 mini)"
        if "esp32" in chip_low:
            return "ESP32 board family"
        return "Unknown ESP board model"

    def _guess_teensy_model(self, devices, selected_mcu: str):
        for dev in devices:
            name = (dev.get("name") or "").lower()
            if "4.1" in name:
                return "Teensy 4.1 (from USB name)"
            if "4.0" in name:
                return "Teensy 4.0 (from USB name)"
            if "3.2" in name:
                return "Teensy 3.2 (from USB name)"
            if "3.1" in name:
                return "Teensy 3.1 (from USB name)"
            if "3.6" in name:
                return "Teensy 3.6 (from USB name)"
            if "3.5" in name:
                return "Teensy 3.5 (from USB name)"
            if "lc" in name:
                return "Teensy LC (from USB name)"
        if selected_mcu == "TEENSY40":
            return "Teensy 4.x class (from selected MCU)"
        if selected_mcu == "TEENSY32":
            return "Teensy 3.1/3.2 class (from selected MCU)"
        return "Unknown Teensy model"

    def _run_async(self, fn):
        if self.worker and self.worker.is_alive():
            self.log_queue.put("Another task is already running.")
            return

        def wrapped():
            try:
                fn()
            finally:
                QTimer.singleShot(0, self.refresh_all)

        self._set_busy(True)
        self.worker = threading.Thread(target=wrapped, daemon=True)
        self.worker.start()

    def flash_wemos(self):
        port = self.wemos_port.currentText().strip()
        fw = self.wemos_fw.currentText().strip()
        baud = self.wemos_baud.currentText().strip() or "921600"
        esptool = preferred_esptool_cmd()

        if not port:
            self.log_queue.put("Select a serial port first.")
            return
        if not fw:
            self.log_queue.put("Select a Wemos firmware first.")
            return
        if not esptool:
            self.log_queue.put("esptool not available in this app build.")
            return

        fw_path = str(WEMOS_DIR / fw)
        self.active_flash_target = "wemos"
        if hasattr(self, "wemos_log"):
            self.wemos_log.clear()

        def task():
            if self.wemos_erase.isChecked():
                erase_args = ["--port", port, "erase_flash"]
                rc = self._run_esptool(erase_args) if esptool == EMBEDDED_ESPTOOL else self._run_cmd([esptool] + erase_args)
                if rc != 0:
                    return
            write_args = ["--port", port, "--baud", baud, "write_flash", "0x00000", fw_path]
            if esptool == EMBEDDED_ESPTOOL:
                self._run_esptool(write_args)
            else:
                self._run_cmd([esptool] + write_args)

        self._run_async(task)

    def read_wemos_info(self):
        port = self.wemos_port.currentText().strip()
        baud = self.wemos_baud.currentText().strip() or "921600"
        fw = self.wemos_fw.currentText().strip()
        fw_files = sorted(p.name for p in WEMOS_DIR.glob("*.bin"))
        esptool = preferred_esptool_cmd()
        if not esptool:
            self.log_queue.put("esptool not available in this app build.")
            return

        self.active_flash_target = "wemos"
        if hasattr(self, "wemos_log"):
            self.wemos_log.clear()

        def task():
            ports = serial_ports()
            port_detected = bool(port and port in ports)
            self.log_queue.put("=== Wemos Device Info ===")
            self.log_queue.put(f"Selected Port: {port or '(none)'}")
            self.log_queue.put(f"Port Detected: {'yes' if port_detected else 'no'}")
            self.log_queue.put(f"Detected Serial Ports: {len(ports)}")
            if ports:
                self.log_queue.put("Ports: " + ", ".join(ports))
            self.log_queue.put(f"Baud: {baud}")
            self.log_queue.put(f"Selected Firmware: {fw or '(none)'}")
            self.log_queue.put(f"Available Wemos Firmware Files: {len(fw_files)}")

            if esptool == EMBEDDED_ESPTOOL:
                rc, tool_ver = self._capture_esptool(["version"])
                self.log_queue.put("esptool Path: embedded (bundled)")
            else:
                rc, tool_ver = self._capture_cmd([esptool, "version"])
                self.log_queue.put(f"esptool Path: {esptool}")
            if rc == 0 and tool_ver:
                first_line = tool_ver.splitlines()[0]
                self.log_queue.put(f"esptool Version: {first_line}")
            else:
                self.log_queue.put("esptool Version: (could not read)")

            wemos_usb = self._collect_wemos_usb_devices()
            self.log_queue.put(f"Likely Wemos/ESP USB Devices: {len(wemos_usb)}")
            for idx, dev in enumerate(wemos_usb, 1):
                self.log_queue.put(
                    f"{idx}. Name={dev['name']} | Vendor={dev['vendor']} | Product={dev['product']} | "
                    f"Manufacturer={dev['manufacturer']} | Serial={dev['serial']}"
                )

            if not port:
                self.log_queue.put("No port selected, skipping chip queries.")
                self.log_queue.put("")
                return

            self.log_queue.put("")
            self.log_queue.put("Running read-only chip queries...")
            cmds = [
                ["--port", port, "--baud", baud, "chip_id"],
                ["--port", port, "--baud", baud, "flash_id"],
                ["--port", port, "--baud", baud, "read_mac"],
            ]
            success = False
            combined = []
            for cmd in cmds:
                if esptool == EMBEDDED_ESPTOOL:
                    rc, out = self._capture_esptool(cmd)
                    self.log_queue.put("$ esptool " + " ".join(cmd))
                else:
                    rc, out = self._capture_cmd([esptool] + cmd)
                    self.log_queue.put("$ " + " ".join([esptool] + cmd))
                if out:
                    for line in out.splitlines():
                        self.log_queue.put(line)
                    combined.append(out)
                self.log_queue.put("OK" if rc == 0 else f"FAILED (exit {rc})")
                self.log_queue.put("")
                if rc == 0:
                    success = True
            chip_text = ""
            flash_text = ""
            for line in "\n".join(combined).splitlines():
                low = line.lower()
                if "chip is" in low:
                    chip_text = line.split("chip is", 1)[-1].strip(" :")
                if "detected flash size" in low and ":" in line:
                    flash_text = line.split(":", 1)[1].strip()
            self.log_queue.put(f"Model Guess: {self._guess_esp_model(chip_text, flash_text)}")
            if not success:
                self.log_queue.put("Chip queries failed. Check serial port, cable, and boot mode.")
            self.log_queue.put("Note: firmware file name/version cannot be reliably read from device flash.")

        self._run_async(task)

    def flash_teensy(self):
        port = self.teensy_port.currentText().strip()
        fw = self.teensy_fw.currentText().strip()
        mcu = self.teensy_mcu.currentText().strip()
        cli = preferred_teensy_cli()

        if not fw:
            self.log_queue.put("Select a Teensy firmware first.")
            return
        if not cli:
            self.log_queue.put("teensy_loader_cli not found in PATH.")
            return

        fw_path = str(TEENSY_DIR / fw)
        mcu_map = {"TEENSY32": "mk20dx256", "TEENSY40": "imxrt1062"}
        self.active_flash_target = "teensy"
        if hasattr(self, "teensy_log"):
            self.teensy_log.clear()

        def task():
            if port:
                self.log_queue.put(f"Selected serial port: {port} (teensy_loader_cli auto-detects USB device)")
            self._run_cmd([cli, "--mcu", mcu_map.get(mcu, "imxrt1062"), "-w", "-v", fw_path])

        self._run_async(task)

    def _collect_usb_devices_by_tokens(self, tokens=None):
        tokens = [str(t).lower() for t in (tokens or []) if str(t).strip()]
        found = []

        if sys.platform == "darwin":
            try:
                out = subprocess.check_output(
                    ["system_profiler", "SPUSBDataType", "-json"],
                    text=True,
                    stderr=subprocess.DEVNULL,
                )
                data = json.loads(out)
            except Exception:
                data = {}

            def walk(items, path=""):
                if not isinstance(items, list):
                    return
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    name = item.get("_name", "")
                    item_path = f"{path}/{name}" if path else name
                    vendor = item.get("vendor_id", "")
                    product = item.get("product_id", "")
                    serial = item.get("serial_num", "")
                    manufacturer = item.get("manufacturer", "")
                    haystack = f"{name} {vendor} {manufacturer}".lower()
                    matches_filter = not tokens or any(token in haystack for token in tokens)
                    if matches_filter and (vendor or product or serial or manufacturer):
                        found.append(
                            {
                                "name": name or "Unknown",
                                "vendor": vendor or "Unknown",
                                "product": product or "Unknown",
                                "serial": serial or "Unknown",
                                "manufacturer": manufacturer or "Unknown",
                                "path": item_path or "Unknown",
                                "location_id": item.get("location_id") or "Unknown",
                                "version": item.get("version") or "Unknown",
                                "speed": item.get("speed") or "Unknown",
                            }
                        )
                    walk(item.get("_items", []), item_path)

            walk(data.get("SPUSBDataType", []))
            return found

        if sys.platform.startswith("linux"):
            try:
                out = subprocess.check_output(["lsusb"], text=True, stderr=subprocess.DEVNULL)
            except Exception:
                out = ""

            for line in out.splitlines():
                m = re.search(r"ID\s+([0-9a-fA-F]{4}):([0-9a-fA-F]{4})\s*(.*)$", line)
                if not m:
                    continue
                vendor = f"0x{m.group(1).lower()}"
                product = f"0x{m.group(2).lower()}"
                name = (m.group(3) or "").strip() or "Unknown"
                haystack = f"{line} {name} {vendor} {product}".lower()
                if tokens and not any(token in haystack for token in tokens):
                    continue
                found.append(
                    {
                        "name": name,
                        "vendor": vendor,
                        "product": product,
                        "serial": "Unknown",
                        "manufacturer": "Unknown",
                        "path": line.strip(),
                        "location_id": "Unknown",
                        "version": "Unknown",
                        "speed": "Unknown",
                    }
                )
            return found

        return found

    def _collect_teensy_usb_devices(self):
        return self._collect_usb_devices_by_tokens(["teensy", "pjrc", "0x16c0"])

    def _collect_wemos_usb_devices(self):
        return self._collect_usb_devices_by_tokens(
            [
                "wch",
                "silicon labs",
                "cp210",
                "ch340",
                "esp",
                "usb serial",
                "0x1a86",
                "0x10c4",
                "0x0403",
            ]
        )

    def read_teensy_info(self):
        self.active_flash_target = "teensy"
        if hasattr(self, "teensy_log"):
            self.teensy_log.clear()
        port = self.teensy_port.currentText().strip()
        selected_mcu = self.teensy_mcu.currentText().strip()
        fw = self.teensy_fw.currentText().strip()
        fw_count = self.teensy_fw.count()
        cli = preferred_teensy_cli()

        def task():
            ports = serial_ports()
            port_detected = bool(port and port in ports)
            fw_path = TEENSY_DIR / fw if fw else None
            fw_size = fw_path.stat().st_size if fw_path and fw_path.exists() else 0
            self.log_queue.put("=== Teensy Device Info ===")
            self.log_queue.put(f"Selected Port: {port or '(none)'}")
            self.log_queue.put(f"Port Detected: {'yes' if port_detected else 'no'}")
            self.log_queue.put(f"Detected Serial Ports: {len(ports)}")
            if ports:
                self.log_queue.put("Ports: " + ", ".join(ports))
            self.log_queue.put(f"Selected MCU: {selected_mcu}")
            self.log_queue.put(f"Selected Firmware: {fw or '(none)'}")
            if fw:
                self.log_queue.put(f"Firmware File Exists: {'yes' if fw_path.exists() else 'no'}")
                self.log_queue.put(f"Firmware Size (bytes): {fw_size}")
            self.log_queue.put(f"Available Teensy Firmware Files: {fw_count}")

            if cli:
                self.log_queue.put(f"teensy_loader_cli Path: {cli}")
                rc, help_txt = self._capture_cmd([cli, "--help"])
                if rc == 0 and help_txt:
                    first = help_txt.splitlines()[0]
                    self.log_queue.put(f"teensy_loader_cli Info: {first}")
                else:
                    self.log_queue.put("teensy_loader_cli Info: (could not read)")
            else:
                self.log_queue.put("teensy_loader_cli: missing")

            devices = self._collect_teensy_usb_devices()
            if not devices:
                self.log_queue.put("Detected Teensy/PJRC USB Devices: 0")
                self.log_queue.put("Tip: press Teensy program button and try again.")
            else:
                self.log_queue.put(f"Detected Teensy/PJRC USB Devices: {len(devices)}")
                for idx, dev in enumerate(devices, 1):
                    self.log_queue.put(
                        f"{idx}. Name={dev['name']} | Vendor={dev['vendor']} | Product={dev['product']} | "
                        f"Manufacturer={dev['manufacturer']} | Serial={dev['serial']}"
                    )
            self.log_queue.put(f"Model Guess: {self._guess_teensy_model(devices, selected_mcu)}")
            self.log_queue.put("Note: firmware name/content cannot be read from Teensy bootloader.")

        self._run_async(task)

    # Cabinet configurator (DirectOutput cabinet.xml)
    def _text_to_bool(self, text: str, default: bool = False) -> bool:
        if text is None:
            return default
        return text.strip().lower() in {"1", "true", "yes", "on"}

    def _safe_int(self, text: str, default: int = 0) -> int:
        try:
            return int(str(text).strip())
        except Exception:
            return default

    def _best_serial_port(self, ports):
        if not ports:
            return ""
        ranked_tokens = [
            "usbmodem",
            "usbserial",
            "wchusbserial",
            "slab_usbtouart",
            "ttyusb",
            "ttyacm",
        ]
        lowered = [(p, p.lower()) for p in ports]
        for token in ranked_tokens:
            for original, low in lowered:
                if token in low:
                    return original
        return ports[0]

    def _wemos_candidate_ports(self, ports):
        # Accept only likely USB serial adapters used by ESP/Wemos boards.
        if not ports:
            return []

        fallback_tokens = (
            "ttyusb",
            "ttyacm",
            "usbmodem",
            "usbserial",
            "wchusbserial",
            "slab_usbtouart",
            "ch340",
            "ch341",
            "ch910",
            "cp210",
            "silicon labs",
            "esp",
        )
        known_vid_pid = {
            (0x1A86, 0x7523),  # CH340
            (0x1A86, 0x55D3),  # CH9102
            (0x1A86, 0x55D4),  # CH9102
            (0x10C4, 0xEA60),  # CP210x
            (0x303A, 0x1001),  # Espressif USB Serial/JTAG
        }
        wanted = {str(p).strip() for p in ports if str(p).strip()}
        candidates = set()

        if serial_list_ports is not None:
            try:
                for info in serial_list_ports.comports():
                    device = str(getattr(info, "device", "") or "").strip()
                    if not device or device not in wanted:
                        continue

                    low_parts = [
                        device.lower(),
                        str(getattr(info, "description", "") or "").lower(),
                        str(getattr(info, "manufacturer", "") or "").lower(),
                        str(getattr(info, "product", "") or "").lower(),
                        str(getattr(info, "hwid", "") or "").lower(),
                        str(getattr(info, "name", "") or "").lower(),
                    ]
                    vid = getattr(info, "vid", None)
                    pid = getattr(info, "pid", None)

                    if isinstance(vid, int) and isinstance(pid, int) and (vid, pid) in known_vid_pid:
                        candidates.add(device)
                        continue
                    if any(token in value for value in low_parts for token in fallback_tokens):
                        candidates.add(device)
            except Exception:
                pass

        if not candidates:
            for p in ports:
                low = p.lower()
                if any(token in low for token in ("ttyusb", "ttyacm", "usbmodem", "usbserial")):
                    candidates.add(p)

        ordered = [p for p in ports if p in candidates]
        return ordered

    def _set_detect_status(self, label: QLabel, text: str, detected: bool):
        color = "#28c840" if detected else "#e14b4b"
        label.setText(text)
        label.setStyleSheet(f"color: {color}; font-weight: 700;")

    def _detect_wemos_port(self):
        ports = serial_ports()
        if not ports:
            QMessageBox.information(self, "Detect Device", "No device detected.")
            self._set_detect_status(self.wemos_detect_status, "Not Detected", False)
            return

        self.wemos_port.clear()
        self.wemos_port.addItems(ports)

        candidates = self._wemos_candidate_ports(ports)
        if not candidates:
            chosen = self._best_serial_port(ports)
            self.wemos_port.setCurrentText(chosen)
            self._set_detect_status(self.wemos_detect_status, "Not Detected", False)
            self.log_queue.put(f"Wemos detect: no likely Wemos port. Selected generic port {chosen}")
            QMessageBox.information(
                self,
                "Detect Device",
                "No likely Wemos/ESP USB serial device detected.\n"
                "Plug in the board and use a data USB cable.",
            )
            return

        chosen = self._best_serial_port(candidates)
        self.wemos_port.setCurrentText(chosen)
        self._set_detect_status(self.wemos_detect_status, f"Detected: {chosen}", True)
        self.log_queue.put(f"Wemos detect: {chosen}")

    def _detect_teensy_port(self):
        ports = serial_ports()
        if not ports:
            QMessageBox.information(self, "Detect Device", "No device detected.")
            self._set_detect_status(self.teensy_detect_status, "Not Detected", False)
            return
        chosen = self._best_serial_port(ports)
        self.teensy_port.clear()
        self.teensy_port.addItems(ports)
        self.teensy_port.setCurrentText(chosen)
        self._set_detect_status(self.teensy_detect_status, f"Detected: {chosen}", True)
        self.log_queue.put(f"Teensy detect: {chosen}")

    def _detect_controller_port(self):
        ports = serial_ports()
        if not ports:
            fallback = default_controller_port()
            self.ctrl_port.setCurrentText(fallback)
            self.log_queue.put(f"No serial devices found. Using default {fallback}.")
            QMessageBox.information(self, "Detect Device", "No device detected.")
            return
        chosen = self._best_serial_port(ports)
        self.ctrl_port.clear()
        self.ctrl_port.addItems(ports)
        self.ctrl_port.setCurrentText(chosen)
        self.log_queue.put(f"Detected controller port: {chosen}")

    def _controller_from_form(self):
        name = self.ctrl_name.text().strip() or "Controller1"
        com_port_name = self.ctrl_port.currentText().strip() or default_controller_port()
        idx = self.ctrl_list.currentRow()
        existing_leds = [0] * 8
        if 0 <= idx < len(self.controllers):
            leds = self.controllers[idx].get("number_of_leds", [0] * 8)
            existing_leds = [int(leds[i]) if i < len(leds) else 0 for i in range(8)]
        return {
            "name": name,
            "type": self.ctrl_type.currentText().strip() or "WemosD1MPStripController",
            "wemos_output_mode": self.ctrl_wemos_output_mode.currentData() or "one_based",
            "com_port_name": com_port_name,
            "com_port_dtr_enable": self.ctrl_dtr_enable.isChecked(),
            "com_port_timeout_ms": self.ctrl_timeout.value(),
            "com_port_baud_rate": self.ctrl_baud.value(),
            "com_port_open_wait_ms": self.ctrl_open_wait.value(),
            "com_port_handshake_start_wait_ms": self.ctrl_hs_start_wait.value(),
            "com_port_handshake_end_wait_ms": self.ctrl_hs_end_wait.value(),
            "send_per_ledstrip_length": self.ctrl_send_len.isChecked(),
            "use_compression": False,
            "test_on_connect": self.ctrl_test_on_connect.isChecked(),
            "number_of_leds": existing_leds,
        }

    def _add_controller(self):
        ctrl = self._controller_from_form()
        ctrl["number_of_leds"] = [0] * 8
        self.controllers.append(ctrl)
        self.ctrl_list.addItem(f"{ctrl['name']} ({ctrl['type']})")
        self._refresh_output_controller_names()

    def _update_controller(self):
        idx = self.ctrl_list.currentRow()
        if idx < 0:
            QMessageBox.information(self, "Update controller", "Select a controller first.")
            return
        ctrl = self._controller_from_form()
        self.controllers[idx] = ctrl
        self.ctrl_list.item(idx).setText(f"{ctrl['name']} ({ctrl['type']})")
        self._refresh_output_controller_names()

    def _remove_controller(self):
        idx = self.ctrl_list.currentRow()
        if idx < 0:
            return
        del self.controllers[idx]
        self.ctrl_list.takeItem(idx)
        self._refresh_output_controller_names()

    def _load_selected_controller(self, idx: int):
        if idx < 0 or idx >= len(self.controllers):
            return
        c = self.controllers[idx]
        self.ctrl_name.setText(c.get("name", ""))
        controller_type = c.get("type", "WemosD1MPStripController")
        if self.ctrl_type.findText(controller_type) < 0:
            self.ctrl_type.addItem(controller_type)
        self.ctrl_type.setCurrentText(controller_type)
        mode = (c.get("wemos_output_mode", "one_based") or "one_based").strip()
        mode_idx = self.ctrl_wemos_output_mode.findData(mode)
        if mode_idx < 0:
            mode_idx = self.ctrl_wemos_output_mode.findData("one_based")
        if mode_idx >= 0:
            self.ctrl_wemos_output_mode.setCurrentIndex(mode_idx)
        self.ctrl_port.setCurrentText(c.get("com_port_name", default_controller_port()))
        self.ctrl_dtr_enable.setChecked(bool(c.get("com_port_dtr_enable", True)))
        self.ctrl_timeout.setValue(int(c.get("com_port_timeout_ms", 300)))
        self.ctrl_baud.setValue(int(c.get("com_port_baud_rate", 2000000)))
        self.ctrl_open_wait.setValue(int(c.get("com_port_open_wait_ms", 300)))
        self.ctrl_hs_start_wait.setValue(int(c.get("com_port_handshake_start_wait_ms", 100)))
        self.ctrl_hs_end_wait.setValue(int(c.get("com_port_handshake_end_wait_ms", 100)))
        self.ctrl_send_len.setChecked(bool(c.get("send_per_ledstrip_length", True)))
        self.ctrl_use_compression.setChecked(False)
        self.ctrl_test_on_connect.setChecked(bool(c.get("test_on_connect", False)))
        self._update_controller_preview()

    def _strip_from_form(self):
        output_controller_name = self.strip_output_controller.currentText().strip()
        if not output_controller_name:
            names = [c.get("name", "").strip() for c in self.controllers if c.get("name", "").strip()]
            if len(names) == 1:
                output_controller_name = names[0]
        output_input = self.strip_output_input.currentData()
        if output_input is None:
            output_input = 1
        return {
            "name": self.strip_name.text().strip() or "LedStrip",
            "width": self.strip_width.value(),
            "height": self.strip_height.value(),
            "led_strip_arrangement": self.strip_arrangement.currentText().strip() or "TopDownLeftRight",
            "color_order": self.strip_color_order.currentText().strip() or "RGB",
            "first_led_number": self.strip_first_led.value(),
            "fading_curve_name": self.strip_curve.text().strip() or "SwissLizardsLedCurve",
            "brightness": 100,
            "output_controller_name": output_controller_name,
            "output_input": int(output_input),
        }

    def _advance_output_input(self, current_input: int):
        next_input = current_input + 1
        if next_input > 8:
            next_input = 1
        idx = self.strip_output_input.findData(next_input)
        if idx >= 0:
            self.strip_output_input.setCurrentIndex(idx)

    def _sync_controller_led_counts_from_strips(self):
        auto_counts = {}
        for c in self.controllers:
            name = c.get("name", "").strip()
            if name:
                auto_counts[name] = [0] * 8

        auto_used = set()
        for s in self.led_strips:
            controller_name = s.get("output_controller_name", "").strip()
            output_input = s.get("output_input")
            if controller_name not in auto_counts:
                continue
            if not isinstance(output_input, int) or output_input < 1 or output_input > 8:
                continue
            led_count = max(1, int(s.get("width", 1)) * int(s.get("height", 1)))
            auto_counts[controller_name][output_input - 1] += led_count
            auto_used.add(controller_name)

        for c in self.controllers:
            name = c.get("name", "").strip()
            if name in auto_used:
                c["number_of_leds"] = auto_counts[name]

    def _next_first_led_number(self) -> int:
        next_led = 1
        for strip in self.led_strips:
            width = int(strip.get("width", 1))
            height = int(strip.get("height", 1))
            next_led += max(1, width * height)
        return next_led

    def _resequence_strip_first_leds(self):
        current = 1
        for strip in self.led_strips:
            strip["first_led_number"] = current
            width = int(strip.get("width", 1))
            height = int(strip.get("height", 1))
            current += max(1, width * height)

    def _add_strip(self):
        strip = self._strip_from_form()
        self.led_strips.append(strip)
        self._resequence_strip_first_leds()
        self._sync_controller_led_counts_from_strips()
        self.strip_list.addItem(strip["name"])
        self.strip_first_led.setValue(self._next_first_led_number())
        self._advance_output_input(int(strip.get("output_input", 1)))
        self._load_selected_controller(self.ctrl_list.currentRow())

    def _update_strip(self):
        idx = self.strip_list.currentRow()
        if idx < 0:
            QMessageBox.information(self, "Update strip", "Select a strip first.")
            return
        strip = self._strip_from_form()
        self.led_strips[idx] = strip
        self._resequence_strip_first_leds()
        self._sync_controller_led_counts_from_strips()
        self.strip_list.item(idx).setText(strip["name"])
        self._load_selected_strip(idx)
        self.strip_first_led.setValue(self._next_first_led_number())
        self._load_selected_controller(self.ctrl_list.currentRow())

    def _remove_strip(self):
        idx = self.strip_list.currentRow()
        if idx < 0:
            return
        del self.led_strips[idx]
        self._resequence_strip_first_leds()
        self._sync_controller_led_counts_from_strips()
        self.strip_list.takeItem(idx)
        self.strip_first_led.setValue(self._next_first_led_number())
        self._load_selected_controller(self.ctrl_list.currentRow())

    def _move_strip_up(self):
        idx = self.strip_list.currentRow()
        if idx <= 0 or idx >= len(self.led_strips):
            return
        self.led_strips[idx - 1], self.led_strips[idx] = self.led_strips[idx], self.led_strips[idx - 1]
        item = self.strip_list.takeItem(idx)
        self.strip_list.insertItem(idx - 1, item)
        self.strip_list.setCurrentRow(idx - 1)
        self._resequence_strip_first_leds()
        self._sync_controller_led_counts_from_strips()
        self.strip_first_led.setValue(self._next_first_led_number())
        self._load_selected_strip(idx - 1)
        self._load_selected_controller(self.ctrl_list.currentRow())

    def _move_strip_down(self):
        idx = self.strip_list.currentRow()
        if idx < 0 or idx >= len(self.led_strips) - 1:
            return
        self.led_strips[idx], self.led_strips[idx + 1] = self.led_strips[idx + 1], self.led_strips[idx]
        item = self.strip_list.takeItem(idx)
        self.strip_list.insertItem(idx + 1, item)
        self.strip_list.setCurrentRow(idx + 1)
        self._resequence_strip_first_leds()
        self._sync_controller_led_counts_from_strips()
        self.strip_first_led.setValue(self._next_first_led_number())
        self._load_selected_strip(idx + 1)
        self._load_selected_controller(self.ctrl_list.currentRow())

    def _load_selected_strip(self, idx: int):
        if idx < 0 or idx >= len(self.led_strips):
            return
        s = self.led_strips[idx]
        self._loading_strip_form = True
        try:
            self.strip_name.setText(s.get("name", ""))
            self.strip_width.setValue(int(s.get("width", 1)))
            self.strip_height.setValue(int(s.get("height", 144)))
            self.strip_arrangement.setCurrentText(s.get("led_strip_arrangement", "TopDownLeftRight"))
            self.strip_color_order.setCurrentText(s.get("color_order", "RGB"))
            self.strip_first_led.setValue(int(s.get("first_led_number", 1)))
            self.strip_curve.setText(s.get("fading_curve_name", "SwissLizardsLedCurve"))
            self.strip_brightness.setValue(int(s.get("brightness", 100)))
            self.strip_output_controller.setCurrentText(s.get("output_controller_name", ""))
            output_input = int(s.get("output_input", 1))
            input_idx = self.strip_output_input.findData(output_input)
            self.strip_output_input.setCurrentIndex(input_idx if input_idx >= 0 else 0)
        finally:
            self._loading_strip_form = False

    def _autosave_selected_strip_from_form(self, *_args):
        if self._loading_strip_form:
            return
        idx = self.strip_list.currentRow()
        if idx < 0 or idx >= len(self.led_strips):
            return
        strip = self._strip_from_form()
        self.led_strips[idx] = strip
        self._resequence_strip_first_leds()
        self._sync_controller_led_counts_from_strips()
        item = self.strip_list.item(idx)
        if item is not None:
            item.setText(strip["name"])
        # Refresh calculated fields/counters after autosave.
        self._load_selected_strip(idx)
        self._load_selected_controller(self.ctrl_list.currentRow())

    def _ordered_coords_for_arrangement(self, width: int, height: int, arrangement: str):
        width = max(1, int(width))
        height = max(1, int(height))
        arr = (arrangement or "TopDownLeftRight").strip()

        def rrange(top_down: bool):
            return range(height) if top_down else range(height - 1, -1, -1)

        def crange(left_right: bool):
            return range(width) if left_right else range(width - 1, -1, -1)

        coords = []

        if arr in ("LeftRightTopDown", "LeftRightBottomUp", "RightLeftTopDown", "RightLeftBottomUp"):
            top_down = "TopDown" in arr
            left_right = arr.startswith("LeftRight")
            for y in rrange(top_down):
                cols = list(crange(left_right))
                for x in cols:
                    coords.append((x, y))
            return coords

        if arr in (
            "LeftRightAlternateTopDown",
            "LeftRightAlternateBottomUp",
            "RightLeftAlternateTopDown",
            "RightLeftAlternateBottomUp",
        ):
            top_down = "TopDown" in arr
            left_right = arr.startswith("LeftRight")
            for row_idx, y in enumerate(rrange(top_down)):
                cols = list(crange(left_right))
                if row_idx % 2 == 1:
                    cols.reverse()
                for x in cols:
                    coords.append((x, y))
            return coords

        if arr in ("TopDownLeftRight", "TopDownRightLeft", "BottomUpLeftRight", "BottomUpRightLeft"):
            left_right = arr.endswith("LeftRight")
            top_down = arr.startswith("TopDown")
            for x in crange(left_right):
                rows = list(rrange(top_down))
                for y in rows:
                    coords.append((x, y))
            return coords

        if arr in (
            "TopDownAlternateLeftRight",
            "TopDownAlternateRightLeft",
            "BottomUpAlternateLeftRight",
            "BottomUpAlternateRightLeft",
        ):
            left_right = arr.endswith("LeftRight")
            top_down = arr.startswith("TopDown")
            for col_idx, x in enumerate(crange(left_right)):
                rows = list(rrange(top_down))
                if col_idx % 2 == 1:
                    rows.reverse()
                for y in rows:
                    coords.append((x, y))
            return coords

        # Fallback
        for y in range(height):
            for x in range(width):
                coords.append((x, y))
        return coords

    def _preview_selected_strip_direction(self):
        idx = self.strip_list.currentRow()
        if 0 <= idx < len(self.led_strips):
            strip = self.led_strips[idx]
            name = strip.get("name", "LedStrip")
            width = max(1, int(strip.get("width", 1)))
            height = max(1, int(strip.get("height", 1)))
            arrangement = strip.get("led_strip_arrangement", "TopDownLeftRight")
        else:
            # Allow direction preview from the strip form without requiring list selection.
            name = self.strip_name.text().strip() or "LedStrip (Form)"
            width = max(1, int(self.strip_width.value()))
            height = max(1, int(self.strip_height.value()))
            arrangement = self.strip_arrangement.currentText().strip() or "TopDownLeftRight"

        is_alternating = "Alternate" in arrangement
        total_leds = max(1, width * height)
        # Non-alternating: always show a 1-led-wide preview.
        # Alternating: use a demo matrix in landscape so zig-zag direction is clear.
        if is_alternating:
            preview_w = 32
            preview_h = 8
            demo_mode = True
        else:
            preview_w = 1
            preview_h = min(total_leds, 24)
            demo_mode = True
        coords = self._ordered_coords_for_arrangement(preview_w, preview_h, arrangement)
        if not coords:
            QMessageBox.warning(self, "Preview direction", "Could not build LED order preview.")
            return

        dlg = QDialog(self)
        dlg.setWindowTitle(f"Direction Preview - {name}")
        dlg.resize(680, 560)
        dlg.setStyleSheet("background-color: #000000; color: #e8e8e8;")
        layout = QVBoxLayout(dlg)

        if is_alternating:
            mode_txt = "Alternating demo matrix (landscape 32x8)"
        else:
            mode_txt = "Single-column direction preview (1 wide)"
        info = QLabel(
            f"Arrangement: {arrangement} | Strip size: {width}x{height} | Preview: {preview_w}x{preview_h} | {mode_txt}"
        )
        info.setWordWrap(True)
        layout.addWidget(info)

        grid = QTextEdit()
        grid.setReadOnly(True)
        grid.setLineWrapMode(QTextEdit.NoWrap)
        grid.setStyleSheet("background-color: #000000; color: #e8e8e8;")
        layout.addWidget(grid, 1)

        pos = {"i": 0, "trail": []}

        def render_frame():
            i = pos["i"] % len(coords)
            active = coords[i]
            trail = pos["trail"]
            trail.append(active)
            if len(trail) > 6:
                trail.pop(0)
            lines = []
            for y in range(preview_h):
                row = []
                for x in range(preview_w):
                    pt = (x, y)
                    if pt == active:
                        row.append('<span style="color:#33cc33; font-weight:700;">[]</span>')
                    elif pt in trail:
                        row.append('<span style="color:#ff4d4d; font-weight:700;">::</span>')
                    else:
                        row.append('<span style="color:#9a9a9a;">..</span>')
                lines.append(" ".join(row))
            header = f"LED {i + 1}/{len(coords)}  (x={active[0] + 1}, y={active[1] + 1})"
            html = (
                '<div style="font-family: Menlo, Monaco, Consolas, monospace; font-size: 12px;">'
                f'<div style="font-weight:700; color:#f2b400;">Led Arrangement: {escape(arrangement)}</div>'
                f'<div style="color:#e8e8e8; margin-top:4px;">{escape(header)}</div>'
                '<pre style="margin-top:8px; color:#d0d0d0;">'
                + "\n".join(lines)
                + "</pre></div>"
            )
            grid.setHtml(html)
            pos["i"] = (i + 1) % len(coords)

        timer = QTimer(dlg)
        timer.timeout.connect(render_frame)
        timer.start(55)
        render_frame()

        btns = QDialogButtonBox(QDialogButtonBox.Close)
        btns.button(QDialogButtonBox.Close).clicked.connect(dlg.close)
        layout.addWidget(btns)
        dlg.finished.connect(lambda _r: timer.stop())
        dlg.exec()

    def _find_controller_by_name(self, name: str):
        target = (name or "").strip()
        for c in self.controllers:
            if (c.get("name", "").strip()) == target:
                return c
        return None

    def _controller_output_span(self, ctrl, output_index: int, fallback_len: int):
        idx = max(0, min(7, int(output_index)))
        fallback = max(1, int(fallback_len))
        leds = ctrl.get("number_of_leds", []) if isinstance(ctrl, dict) else []
        counts = []
        for i in range(8):
            try:
                n = int(leds[i]) if i < len(leds) else 0
            except Exception:
                n = 0
            counts.append(max(0, n))

        span = counts[idx] if counts[idx] > 0 else fallback
        start = sum(counts[:idx])
        if start < 0:
            start = 0
        return start, span

    def _protocol_output_id_for_controller(self, ctrl, ctrl_type: str, output_input: int, output_index: int):
        if "Wemos" not in (ctrl_type or ""):
            return max(0, min(7, int(output_index)))
        mode = (ctrl.get("wemos_output_mode", "one_based") if isinstance(ctrl, dict) else "one_based") or "one_based"
        mode = str(mode).strip().lower()
        if mode == "zero_based":
            return max(0, min(7, int(output_index)))
        return max(1, min(8, int(output_input)))

    def _wait_controller_ack(self, ser, timeout_s: float = 1.0):
        end = time.time() + max(0.05, timeout_s)
        while time.time() < end:
            b = ser.read(1)
            if not b:
                continue
            if b == b"A":
                return True
            if b == b"N":
                raise RuntimeError("controller returned NACK")
        raise RuntimeError("timeout waiting for ACK")

    def _word_be(self, value: int):
        v = int(value) & 0xFFFF
        return bytes([(v >> 8) & 0xFF, v & 0xFF])

    def _send_wemos_cmd(self, ser, payload: bytes, expect_ack: bool = True):
        ser.write(payload)
        ser.flush()
        if expect_ack:
            self._wait_controller_ack(ser)

    def _pretest_live_preview_controller(self, port: str, baud: int, strip_name: str, output_input: int):
        if serial is None:
            return False, "pyserial is missing in this runtime."
        try:
            with serial.Serial(port=port, baudrate=baud, timeout=0.2, write_timeout=0.25) as ser:
                try:
                    ser.reset_input_buffer()
                    ser.reset_output_buffer()
                except Exception:
                    pass
                time.sleep(0.05)

                # 'V' returns major + minor version bytes, then ACK.
                ser.write(b"V")
                ser.flush()
                major_b = ser.read(1)
                minor_b = ser.read(1)
                self._wait_controller_ack(ser, timeout_s=1.2)

                if major_b and minor_b:
                    fw_version = f"{major_b[0]}.{minor_b[0]}"
                else:
                    fw_version = "unknown (version bytes not returned)"

                msg = (
                    "Live Preview Pretest\n\n"
                    f"Controller port: {port}\n"
                    f"Baud: {baud}\n"
                    f"Strip: {strip_name}\n"
                    f"Output input: {output_input}\n"
                    f"Controller response: OK (ACK received)\n"
                    f"Firmware version: {fw_version}\n\n"
                    f"Status: Strip{output_input} configured and controller detected.\n\n"
                    "Click OK to start Live Preview."
                )
                return True, msg
        except Exception as e:
            return False, f"Live Preview pretest failed:\n{e}"

    def _strip_live_demo_dims(self, width: int, height: int, arrangement: str):
        # Live hardware preview should use the configured strip dimensions.
        return max(1, int(width)), max(1, int(height))

    def _live_preview_selected_strip_direction(self):
        if serial is None:
            QMessageBox.warning(self, "Live Preview", "pyserial is missing in this runtime.")
            return

        idx = self.strip_list.currentRow()
        if idx < 0 or idx >= len(self.led_strips):
            QMessageBox.information(self, "Live Preview", "Select a strip in the list first.")
            return

        strip = self.led_strips[idx]
        strip_name = strip.get("name", "LedStrip")
        arrangement = strip.get("led_strip_arrangement", "TopDownLeftRight")
        width = max(1, int(strip.get("width", 1)))
        height = max(1, int(strip.get("height", 1)))
        output_input = int(strip.get("output_input", 1))
        output_index = max(0, min(7, output_input - 1))

        controller_name = (strip.get("output_controller_name", "") or "").strip()
        if not controller_name and len(self.controllers) == 1:
            controller_name = (self.controllers[0].get("name", "") or "").strip()
        if not controller_name:
            QMessageBox.warning(self, "Live Preview", "Strip has no Output Controller Name assigned.")
            return

        ctrl = self._find_controller_by_name(controller_name)
        if not ctrl:
            QMessageBox.warning(self, "Live Preview", f'Controller "{controller_name}" not found.')
            return

        port = (ctrl.get("com_port_name", "") or "").strip()
        if not port:
            QMessageBox.warning(self, "Live Preview", "Controller serial port is empty.")
            return

        baud = int(ctrl.get("com_port_baud_rate", 2000000) or 2000000)
        ctrl_type = (ctrl.get("type", "") or "").strip()
        if "Wemos" not in ctrl_type and "Teensy" not in ctrl_type:
            QMessageBox.warning(self, "Live Preview", f"Unsupported controller type: {ctrl_type}")
            return

        demo_w, demo_h = self._strip_live_demo_dims(width, height, arrangement)
        coords = self._ordered_coords_for_arrangement(demo_w, demo_h, arrangement)
        if not coords:
            QMessageBox.warning(self, "Live Preview", "Could not build live preview sequence.")
            return

        ordered_local_indices = []
        for x, y in coords:
            if 0 <= x < demo_w and 0 <= y < demo_h:
                ordered_local_indices.append((y * demo_w) + x)
        if not ordered_local_indices:
            QMessageBox.warning(self, "Live Preview", "Could not map arrangement to strip indices.")
            return
        # Keep order stable while removing accidental duplicates.
        ordered_local_indices = list(dict.fromkeys(ordered_local_indices))
        sequence_len = len(ordered_local_indices)

        strip_start, strip_span = self._controller_output_span(ctrl, output_index, fallback_len=(demo_w * demo_h))
        use_local_port_indexing = "Wemos" in ctrl_type
        # Keep live preview on the legacy/stable output id path.
        protocol_output_id = output_index
        # For Wemos live tests, target only the selected strip span (default 144) on the chosen output.
        if use_local_port_indexing:
            selected_span = int(width) * int(height)
            strip_span = selected_span if selected_span > 0 else 144
            strip_start = 0
        brightness_pct = int(strip.get("brightness", 100))
        if brightness_pct <= 100:
            brightness_byte = max(0, min(255, int(brightness_pct * 255 / 100)))
        else:
            brightness_byte = max(0, min(255, brightness_pct))

        self.log_queue.put("=== Live Preview (Hardware) ===")
        self.log_queue.put(
            f'Strip="{strip_name}" | Arrangement={arrangement} | Demo={demo_w}x{demo_h} | '
            f'Controller="{controller_name}" ({ctrl_type}) | Port={port} | Baud={baud} | '
            f"OutputStart={strip_start} | OutputSpan={strip_span} | Sequence={sequence_len} | "
            f"IndexMode={'local' if use_local_port_indexing else 'global'} | "
            f"ProtocolOutputId={protocol_output_id}"
        )

        ok, pretest_msg = self._pretest_live_preview_controller(port, baud, strip_name, output_input)
        if not ok:
            QMessageBox.warning(self, "Live Preview Pretest", pretest_msg)
            self.log_queue.put(pretest_msg.replace("\n", " | "))
            return
        if QMessageBox.information(
            self,
            "Live Preview Pretest",
            pretest_msg,
            QMessageBox.Ok | QMessageBox.Cancel,
            QMessageBox.Ok,
        ) != QMessageBox.Ok:
            self.log_queue.put("Live Preview canceled by user after pretest.")
            return

        def task():
            try:
                with serial.Serial(port=port, baudrate=baud, timeout=0.15, write_timeout=0.25) as ser:
                    try:
                        ser.reset_input_buffer()
                        ser.reset_output_buffer()
                    except Exception:
                        pass
                    time.sleep(0.06)

                    # Configure strip length context and selected strip length/brightness.
                    self._send_wemos_cmd(ser, b"L" + self._word_be(strip_span))
                    self._send_wemos_cmd(ser, b"Z" + bytes([protocol_output_id, 7]) + self._word_be(strip_span))
                    self._send_wemos_cmd(ser, b"B" + bytes([protocol_output_id, 7, brightness_byte]))

                    # Full-strip sweep signal: start to end over all LEDs.
                    signal_color = (255, 255, 255)
                    for local_idx in range(sequence_len):
                        mapped_led = ordered_local_indices[local_idx]
                        if use_local_port_indexing:
                            active_led = mapped_led
                        else:
                            active_led = strip_start + mapped_led
                        self._send_wemos_cmd(ser, b"C")
                        self._send_wemos_cmd(
                            ser, b"F" + self._word_be(active_led) + self._word_be(1) + bytes(signal_color)
                        )
                        self._send_wemos_cmd(ser, b"O")
                        time.sleep(0.008)

                    # Leave strip clean after preview.
                    self._send_wemos_cmd(ser, b"C")
                    self._send_wemos_cmd(ser, b"O")

                self.log_queue.put("Live Preview done.")
            except Exception as e:
                self.log_queue.put(f"Live Preview failed: {e}")

        self._run_async(task)

    def _pulse_selected_strip_output_port(self):
        if serial is None:
            QMessageBox.warning(self, "Pulse Output Port", "pyserial is missing in this runtime.")
            return

        # Always use the active form values so Output Input selection is applied immediately.
        strip = self._strip_from_form()

        strip_name = strip.get("name", "LedStrip")
        width = max(1, int(strip.get("width", 1)))
        height = max(1, int(strip.get("height", 1)))
        # Read output input directly from UI dropdown for port testing.
        ui_output_input = self.strip_output_input.currentData()
        if ui_output_input is None:
            ui_output_input = self.strip_output_input.currentIndex() + 1
        output_input = max(1, min(8, int(ui_output_input)))
        output_index = max(0, min(7, output_input - 1))

        controller_name = (strip.get("output_controller_name", "") or "").strip()
        if not controller_name and len(self.controllers) == 1:
            controller_name = (self.controllers[0].get("name", "") or "").strip()
        if not controller_name:
            QMessageBox.warning(self, "Pulse Output Port", "Strip has no Output Controller Name assigned.")
            return

        ctrl = self._find_controller_by_name(controller_name)
        if not ctrl:
            QMessageBox.warning(self, "Pulse Output Port", f'Controller "{controller_name}" not found.')
            return

        ctrl_type = (ctrl.get("type", "") or "").strip()
        if "Wemos" not in ctrl_type and "Teensy" not in ctrl_type:
            QMessageBox.warning(self, "Pulse Output Port", f"Unsupported controller type: {ctrl_type}")
            return

        port = (ctrl.get("com_port_name", "") or "").strip()
        if not port:
            QMessageBox.warning(self, "Pulse Output Port", "Controller serial port is empty.")
            return
        baud = int(ctrl.get("com_port_baud_rate", 2000000) or 2000000)
        fallback_len = max(1, width * height)
        strip_start, strip_span = self._controller_output_span(ctrl, output_index, fallback_len)
        strip_span = max(1, int(strip_span))
        is_wemos = "Wemos" in ctrl_type

        if is_wemos:
            # Wemos port test is independent of strip assignment:
            # pulse first 25 local LEDs on the selected output only.
            pulse_led_count = 25
            pulse_start = 0
            cmd_len = 25
            index_mode = "local-port-25"
            # WS2812B Wemos firmware path: use one-based output id (1..8).
            protocol_output_id = output_input
        else:
            pulse_led_count = strip_span
            pulse_start = strip_start
            cmd_len = strip_span
            index_mode = "global"
            protocol_output_id = output_index

        self.log_queue.put(
            f'Pulse Output Port: Strip="{strip_name}" | Output={output_input} | Start={strip_start} | '
            f"Span={strip_span} | Controller={controller_name} | Port={port} | Baud={baud} | "
            f"IndexMode={index_mode} | "
            f"ProtocolOutputId={protocol_output_id} | PulseLeds={pulse_led_count} | CmdLen={cmd_len}"
        )

        def task():
            try:
                with serial.Serial(port=port, baudrate=baud, timeout=0.15, write_timeout=0.25) as ser:
                    try:
                        ser.reset_input_buffer()
                        ser.reset_output_buffer()
                    except Exception:
                        pass
                    time.sleep(0.05)

                    if is_wemos:
                        # Local-port pulse: selected output + first 25 LEDs.
                        self._send_wemos_cmd(ser, b"L" + self._word_be(cmd_len))
                        self._send_wemos_cmd(ser, b"Z" + bytes([protocol_output_id, 7]) + self._word_be(cmd_len))
                        self._send_wemos_cmd(ser, b"B" + bytes([protocol_output_id, 7, 255]))
                        for _ in range(3):
                            self._send_wemos_cmd(ser, b"C")
                            for led_i in range(pulse_led_count):
                                self._send_wemos_cmd(
                                    ser, b"F" + self._word_be(pulse_start + led_i) + self._word_be(1) + bytes([255, 255, 255])
                                )
                            self._send_wemos_cmd(ser, b"O")
                            time.sleep(0.12)
                            self._send_wemos_cmd(ser, b"C")
                            self._send_wemos_cmd(ser, b"O")
                            time.sleep(0.1)
                    else:
                        self._send_wemos_cmd(ser, b"L" + self._word_be(cmd_len))
                        for _ in range(3):
                            self._send_wemos_cmd(ser, b"C")
                            self._send_wemos_cmd(
                                ser, b"F" + self._word_be(pulse_start) + self._word_be(pulse_led_count) + bytes([255, 255, 255])
                            )
                            self._send_wemos_cmd(ser, b"O")
                            time.sleep(0.12)
                            self._send_wemos_cmd(ser, b"C")
                            self._send_wemos_cmd(ser, b"O")
                            time.sleep(0.1)

                self.log_queue.put(f"Pulse Output Port done on output {output_input}.")
            except Exception as e:
                self.log_queue.put(f"Pulse Output Port failed: {e}")

        self._run_async(task)

    def _diagnose_wemos_port_protocol(self):
        if serial is None:
            QMessageBox.warning(self, "Wemos Port Diagnostic", "pyserial is missing in this runtime.")
            return

        strip = self._strip_from_form()
        controller_name = (strip.get("output_controller_name", "") or "").strip()
        if not controller_name and len(self.controllers) == 1:
            controller_name = (self.controllers[0].get("name", "") or "").strip()
        if not controller_name:
            QMessageBox.warning(self, "Wemos Port Diagnostic", "Strip has no Output Controller Name assigned.")
            return

        ctrl = self._find_controller_by_name(controller_name)
        if not ctrl:
            QMessageBox.warning(self, "Wemos Port Diagnostic", f'Controller "{controller_name}" not found.')
            return

        ctrl_type = (ctrl.get("type", "") or "").strip()
        if "Wemos" not in ctrl_type:
            QMessageBox.warning(self, "Wemos Port Diagnostic", "Diagnostic is only for Wemos controllers.")
            return

        port = (ctrl.get("com_port_name", "") or "").strip()
        if not port:
            QMessageBox.warning(self, "Wemos Port Diagnostic", "Controller serial port is empty.")
            return
        baud = int(ctrl.get("com_port_baud_rate", 2000000) or 2000000)

        ui_output_input = self.strip_output_input.currentData()
        if ui_output_input is None:
            ui_output_input = self.strip_output_input.currentIndex() + 1
        output_input = max(1, min(8, int(ui_output_input)))
        output_index = output_input - 1

        cmd_len = 25
        variants = [
            ("zero-based, bank=7", output_index, 7, (255, 0, 0)),
            ("one-based, bank=7", output_input, 7, (0, 255, 0)),
            ("zero-based, bank=0", output_index, 0, (0, 0, 255)),
            ("one-based, bank=0", output_input, 0, (255, 255, 0)),
        ]
        self.log_queue.put(
            f"Wemos Port Diagnostic start: OutputInput={output_input} | Port={port} | Baud={baud} | Variants={len(variants)}"
        )

        def task():
            try:
                with serial.Serial(port=port, baudrate=baud, timeout=0.15, write_timeout=0.25) as ser:
                    for label, proto_id, bank_id, color in variants:
                        r, g, b = color
                        self.log_queue.put(
                            f"Diag attempt: {label} | Z=[{proto_id},{bank_id}] | L={cmd_len} | Color=({r},{g},{b})"
                        )
                        try:
                            try:
                                ser.reset_input_buffer()
                                ser.reset_output_buffer()
                            except Exception:
                                pass
                            time.sleep(0.03)
                            self._send_wemos_cmd(ser, b"L" + self._word_be(cmd_len))
                            self._send_wemos_cmd(ser, b"Z" + bytes([proto_id, bank_id]) + self._word_be(cmd_len))
                            self._send_wemos_cmd(ser, b"B" + bytes([proto_id, bank_id, 255]))
                            self._send_wemos_cmd(ser, b"C")
                            for led_i in range(cmd_len):
                                self._send_wemos_cmd(
                                    ser, b"F" + self._word_be(led_i) + self._word_be(1) + bytes([r, g, b])
                                )
                            self._send_wemos_cmd(ser, b"O")
                            time.sleep(0.45)
                            self._send_wemos_cmd(ser, b"C")
                            self._send_wemos_cmd(ser, b"O")
                            time.sleep(0.1)
                            self.log_queue.put(f"Diag attempt ACK success: {label}")
                        except Exception as attempt_err:
                            self.log_queue.put(f"Diag attempt failed: {label} | {attempt_err}")
                    self.log_queue.put("Wemos Port Diagnostic done.")
            except Exception as e:
                self.log_queue.put(f"Wemos Port Diagnostic failed: {e}")

        self._run_async(task)

    def _refresh_output_controller_names(self):
        current = self.strip_output_controller.currentText()
        names = [c.get("name", "").strip() for c in self.controllers if c.get("name", "").strip()]
        self.strip_output_controller.clear()
        self.strip_output_controller.addItems(names)
        if len(names) == 1:
            self.strip_output_controller.setCurrentText(names[0])
        else:
            self.strip_output_controller.setCurrentText(current)

    def _sainsmart_from_form(self):
        channels = []
        for idx, field in enumerate(self.sain_channel_names, 1):
            txt = field.text().strip()
            if not txt:
                txt = f"{self.sain_name.text().strip() or 'Sainsmart 1'}.{idx:02d}"
            channels.append(txt)
        return {
            "enabled": self.sain_enabled.isChecked(),
            "controller_name": self.sain_name.text().strip() or "Sainsmart 1",
            "serial_number": self.sain_serial.text().strip() or "0x0403:0x6001:12345678",
            "controller_id": self.sain_id.value(),
            "port_number": self.sain_id.value(),
            "ledwiz_number": self.sain_ledwiz.value(),
            "channel_names": channels,
        }

    def _save_sainsmart_state(self):
        self.sainsmart_memory_state = copy.deepcopy(self._sainsmart_from_form())
        self.log_queue.put(
            f"Saved Sainsmart state in memory (Port Number: {self.sainsmart_memory_state.get('port_number', 0)})."
        )

    def _import_sainsmart_state(self):
        state = copy.deepcopy(self._sainsmart_from_form())
        state["enabled"] = True
        self.sainsmart_memory_state = copy.deepcopy(state)
        self._apply_sainsmart_config(state)
        self._generate_summary()
        self.log_queue.put(
            f"Imported current Sainsmart settings into cabinet generator state (Port Number: {state.get('port_number', 0)})."
        )

    def _apply_sainsmart_config(self, data):
        default_name = "Sainsmart 1"
        if not data:
            self.sain_enabled.setChecked(False)
            self.sain_name.setText(default_name)
            self.sain_serial.setText("0x0403:0x6001:12345678")
            self.sain_id.setValue(0)
            self.sain_ledwiz.setValue(40)
            channel_names = self._default_sainsmart_channel_names(default_name)
        else:
            self.sain_enabled.setChecked(bool(data.get("enabled", False)))
            name = data.get("controller_name", default_name) or default_name
            self.sain_name.setText(name)
            self.sain_serial.setText(data.get("serial_number", "0x0403:0x6001:12345678"))
            port_number = int(data.get("port_number", data.get("controller_id", 0)))
            self.sain_id.setValue(port_number)
            self.sain_ledwiz.setValue(int(data.get("ledwiz_number", 40)))
            channel_names = data.get("channel_names") or self._default_sainsmart_channel_names(name)

        for idx, field in enumerate(self.sain_channel_names):
            fallback = self._default_sainsmart_channel_names(self.sain_name.text())[idx]
            value = channel_names[idx] if idx < len(channel_names) and str(channel_names[idx]).strip() else fallback
            field.setText(str(value))

    def _collect_config(self):
        return {
            "cabinet_name": self.cfg_name.text().strip() or "My Cabinet",
            "ledwiz_number": self.cfg_ledwiz_number.value(),
            "controllers": self.controllers,
            "led_strips": self.led_strips,
            "sainsmart": self._sainsmart_from_form(),
        }

    def _apply_config(self, data):
        self.cfg_name.setText(data.get("cabinet_name", "My Cabinet"))
        self.cfg_ledwiz_number.setValue(int(data.get("ledwiz_number", 30)))
        self.controllers = data.get("controllers", [])
        self.ctrl_list.clear()
        for c in self.controllers:
            self.ctrl_list.addItem(f"{c.get('name', 'Controller')} ({c.get('type', 'Unknown')})")
        self._refresh_output_controller_names()

        self.led_strips = data.get("led_strips", [])
        self._resequence_strip_first_leds()
        self.strip_list.clear()
        for s in self.led_strips:
            self.strip_list.addItem(s.get("name", "LedStrip"))
        self.strip_first_led.setValue(self._next_first_led_number())
        self._apply_sainsmart_config(data.get("sainsmart"))

    def _write_xml_value(self, parent, tag, value):
        child = ET.SubElement(parent, tag)
        child.text = str(value)
        return child

    def _config_to_xml_root(self):
        cfg = self._collect_config()
        root = ET.Element(
            "Cabinet",
            {"xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance", "xmlns:xsd": "http://www.w3.org/2001/XMLSchema"},
        )
        self._write_xml_value(root, "Name", cfg["cabinet_name"])
        self._write_xml_value(root, "AutoConfigEnabled", "false")

        output_controllers = ET.SubElement(root, "OutputControllers")
        sainsmart = cfg.get("sainsmart", {})
        if sainsmart.get("enabled"):
            s_port_number = int(sainsmart.get("port_number", sainsmart.get("controller_id", 0)))
            s_ctrl = ET.SubElement(
                output_controllers,
                "FT245RBitbangController",
                {"Name": sainsmart.get("controller_name", "Sainsmart 1")},
            )
            self._write_xml_value(s_ctrl, "SerialNumber", sainsmart.get("serial_number", "0x0403:0x6001:12345678"))
            self._write_xml_value(s_ctrl, "Id", s_port_number)

        for c in cfg["controllers"]:
            ctrl = ET.SubElement(output_controllers, c.get("type") or "WemosD1MPStripController")
            self._write_xml_value(ctrl, "Name", c.get("name", "Controller"))
            leds = c.get("number_of_leds", [0] * 8)
            for i in range(8):
                self._write_xml_value(ctrl, f"NumberOfLedsStrip{i + 1}", int(leds[i]) if i < len(leds) else 0)
            self._write_xml_value(ctrl, "ComPortName", c.get("com_port_name") or default_controller_port())
            self._write_xml_value(ctrl, "ComPortDtrEnable", str(bool(c.get("com_port_dtr_enable", True))).lower())
            self._write_xml_value(ctrl, "ComPortTimeOutMs", int(c.get("com_port_timeout_ms", 300)))
            self._write_xml_value(ctrl, "ComPortBaudRate", int(c.get("com_port_baud_rate", 2000000)))
            self._write_xml_value(ctrl, "ComPortOpenWaitMs", int(c.get("com_port_open_wait_ms", 300)))
            self._write_xml_value(
                ctrl, "ComPortHandshakeStartWaitMs", int(c.get("com_port_handshake_start_wait_ms", 100))
            )
            self._write_xml_value(ctrl, "ComPortHandshakeEndWaitMs", int(c.get("com_port_handshake_end_wait_ms", 100)))
            self._write_xml_value(
                ctrl, "SendPerLedstripLength", str(bool(c.get("send_per_ledstrip_length", True))).lower()
            )
            self._write_xml_value(ctrl, "UseCompression", "false")
            self._write_xml_value(ctrl, "TestOnConnect", str(bool(c.get("test_on_connect", False))).lower())

        toys = ET.SubElement(root, "Toys")
        if sainsmart.get("enabled"):
            s_lw = ET.SubElement(toys, "LedWizEquivalent")
            s_name = sainsmart.get("controller_name", "Sainsmart 1")
            self._write_xml_value(s_lw, "Name", f"{s_name} Equivalent 1")
            s_outputs = ET.SubElement(s_lw, "Outputs")
            channels = sainsmart.get("channel_names") or self._default_sainsmart_channel_names(s_name)
            for idx in range(1, 9):
                out = ET.SubElement(s_outputs, "LedWizEquivalentOutput")
                default_name = f"{s_name}.{idx:02d}"
                output_name = channels[idx - 1] if idx - 1 < len(channels) else default_name
                output_name = str(output_name).strip() or default_name
                self._write_xml_value(out, "OutputName", output_name)
                self._write_xml_value(out, "LedWizEquivalentOutputNumber", idx)
            self._write_xml_value(s_lw, "LedWizNumber", int(sainsmart.get("ledwiz_number", 40)))

        for s in cfg["led_strips"]:
            strip = ET.SubElement(toys, "LedStrip")
            self._write_xml_value(strip, "Name", s.get("name", "LedStrip"))
            self._write_xml_value(strip, "Width", int(s.get("width", 1)))
            self._write_xml_value(strip, "Height", int(s.get("height", 1)))
            self._write_xml_value(strip, "LedStripArrangement", s.get("led_strip_arrangement", "TopDownLeftRight"))
            self._write_xml_value(strip, "ColorOrder", s.get("color_order", "RGB"))
            self._write_xml_value(strip, "FirstLedNumber", int(s.get("first_led_number", 1)))
            self._write_xml_value(strip, "FadingCurveName", s.get("fading_curve_name", "SwissLizardsLedCurve"))
            self._write_xml_value(strip, "Brightness", 100)
            self._write_xml_value(strip, "OutputControllerName", s.get("output_controller_name", ""))

        ledwiz = ET.SubElement(toys, "LedWizEquivalent")
        self._write_xml_value(ledwiz, "Name", f"LedWizEquivalent {cfg['ledwiz_number']}")
        outputs = ET.SubElement(ledwiz, "Outputs")
        for i, s in enumerate(cfg["led_strips"], 1):
            out = ET.SubElement(outputs, "LedWizEquivalentOutput")
            self._write_xml_value(out, "OutputName", s.get("name", f"LedStrip{i}"))
            output_input = s.get("output_input", i)
            if not isinstance(output_input, int) or output_input < 1:
                output_input = i
            # RGB outputs use 3 channels per input: 1->1, 2->4, 3->7, ...
            output_number = ((output_input - 1) * 3) + 1
            self._write_xml_value(out, "LedWizEquivalentOutputNumber", output_number)
        self._write_xml_value(ledwiz, "LedWizNumber", cfg["ledwiz_number"])
        return root

    def _xml_root_to_config(self, root):
        def child_text(node, tag, default=""):
            child = node.find(tag)
            return child.text if child is not None and child.text is not None else default

        def local_tag(tag):
            return tag.split("}", 1)[-1] if "}" in tag else tag

        data = {
            "cabinet_name": child_text(root, "Name", "My Cabinet"),
            "ledwiz_number": 30,
            "controllers": [],
            "led_strips": [],
            "sainsmart": {
                "enabled": False,
                "controller_name": "Sainsmart 1",
                "serial_number": "0x0403:0x6001:12345678",
                "controller_id": 0,
                "port_number": 0,
                "ledwiz_number": 40,
                "channel_names": self._default_sainsmart_channel_names("Sainsmart 1"),
            },
        }

        oc = root.find("OutputControllers")
        if oc is not None:
            for cnode in list(oc):
                ctype = local_tag(cnode.tag)
                if ctype == "FT245RBitbangController":
                    s = data["sainsmart"]
                    s_name = cnode.attrib.get("Name", "").strip() or child_text(cnode, "Name", "Sainsmart 1")
                    s["enabled"] = True
                    s["controller_name"] = s_name
                    s["serial_number"] = child_text(cnode, "SerialNumber", "0x0403:0x6001:12345678")
                    port_number = self._safe_int(child_text(cnode, "Id", "0"), 0)
                    s["controller_id"] = port_number
                    s["port_number"] = port_number
                    if not s.get("channel_names"):
                        s["channel_names"] = self._default_sainsmart_channel_names(s_name)
                    continue

                c = {
                    "name": child_text(cnode, "Name", "Controller"),
                    "type": ctype,
                    "com_port_name": child_text(cnode, "ComPortName", default_controller_port()),
                    "com_port_dtr_enable": self._text_to_bool(child_text(cnode, "ComPortDtrEnable", "true"), True),
                    "com_port_timeout_ms": self._safe_int(child_text(cnode, "ComPortTimeOutMs", "300"), 300),
                    "com_port_baud_rate": self._safe_int(child_text(cnode, "ComPortBaudRate", "2000000"), 2000000),
                    "com_port_open_wait_ms": self._safe_int(child_text(cnode, "ComPortOpenWaitMs", "300"), 300),
                    "com_port_handshake_start_wait_ms": self._safe_int(
                        child_text(cnode, "ComPortHandshakeStartWaitMs", "100"), 100
                    ),
                    "com_port_handshake_end_wait_ms": self._safe_int(
                        child_text(cnode, "ComPortHandshakeEndWaitMs", "100"), 100
                    ),
                    "send_per_ledstrip_length": self._text_to_bool(
                        child_text(cnode, "SendPerLedstripLength", "true"), True
                    ),
                    "use_compression": self._text_to_bool(child_text(cnode, "UseCompression", "false"), False),
                    "test_on_connect": self._text_to_bool(child_text(cnode, "TestOnConnect", "false"), False),
                    "number_of_leds": [],
                }
                for i in range(8):
                    c["number_of_leds"].append(self._safe_int(child_text(cnode, f"NumberOfLedsStrip{i + 1}", "0"), 0))
                data["controllers"].append(c)

        toys = root.find("Toys")
        if toys is not None:
            for snode in toys.findall("LedStrip"):
                strip_name = child_text(snode, "Name", "LedStrip")
                data["led_strips"].append(
                    {
                        "name": strip_name,
                        "width": self._safe_int(child_text(snode, "Width", "1"), 1),
                        "height": self._safe_int(child_text(snode, "Height", "144"), 144),
                        "led_strip_arrangement": child_text(snode, "LedStripArrangement", "TopDownLeftRight"),
                        "color_order": child_text(snode, "ColorOrder", "RGB"),
                        "first_led_number": self._safe_int(child_text(snode, "FirstLedNumber", "1"), 1),
                        "fading_curve_name": child_text(snode, "FadingCurveName", "SwissLizardsLedCurve"),
                        "brightness": self._safe_int(child_text(snode, "Brightness", "100"), 100),
                        "output_controller_name": child_text(snode, "OutputControllerName", ""),
                        "output_input": 1,
                    }
                )

            strip_names = {s["name"] for s in data["led_strips"]}
            output_input_by_name = {}
            for lw in toys.findall("LedWizEquivalent"):
                lw_name = child_text(lw, "Name", "").strip()
                lw_number = self._safe_int(child_text(lw, "LedWizNumber", "0"), 0)
                outputs_node = lw.find("Outputs")
                outputs = []
                if outputs_node is not None:
                    for out_node in outputs_node.findall("LedWizEquivalentOutput"):
                        out_name = child_text(out_node, "OutputName", "").strip()
                        out_num = self._safe_int(child_text(out_node, "LedWizEquivalentOutputNumber", "0"), 0)
                        if out_name and out_num >= 1:
                            outputs.append((out_name, out_num))
                output_numbers = {num for _name, num in outputs}
                has_all_8 = output_numbers == set(range(1, 9))
                has_strip_name = any(name in strip_names for name, _num in outputs)

                if has_all_8 and not has_strip_name:
                    s = data["sainsmart"]
                    s["enabled"] = True
                    if lw_name and " Equivalent" in lw_name and not s.get("controller_name"):
                        s["controller_name"] = lw_name.split(" Equivalent", 1)[0].strip()
                    if lw_number > 0:
                        s["ledwiz_number"] = lw_number
                    channel_names = self._default_sainsmart_channel_names(s.get("controller_name", "Sainsmart 1"))
                    for out_name, out_num in outputs:
                        if 1 <= out_num <= 8:
                            channel_names[out_num - 1] = out_name
                    s["channel_names"] = channel_names
                    continue

                if lw_number > 0:
                    data["ledwiz_number"] = lw_number
                for out_name, out_num in outputs:
                    if out_name in strip_names:
                        # Reverse RGB-group mapping: 1-3->1, 4-6->2, 7-9->3, ...
                        output_input_by_name[out_name] = ((out_num - 1) // 3) + 1

            for strip in data["led_strips"]:
                strip["output_input"] = output_input_by_name.get(strip["name"], 1)

        return data

    def _save_config(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save Cabinet Config", "cabinet.xml", "XML Files (*.xml)")
        if not path:
            return
        root = self._config_to_xml_root()
        Path(path).write_text(self._xml_to_string(root), encoding="utf-8")
        self.cabinet_xml_filename_hint = Path(path).name
        self.log_queue.put(f"Saved XML: {path}")
        self.summary.setPlainText(self._xml_to_string(root))

    def _load_config(self):
        path, _ = QFileDialog.getOpenFileName(self, "Load Cabinet Config", "", "XML Files (*.xml)")
        if not path:
            return
        tree = ET.parse(path)
        data = self._xml_root_to_config(tree.getroot())
        self._apply_config(data)
        self.cabinet_xml_filename_hint = Path(path).name
        self.log_queue.put(f"Loaded XML: {path}")
        self._generate_summary()

    def _sanitize_cabinet_filename_from_name(self):
        name = self.cfg_name.text().strip() or "cabinet"
        clean = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._")
        if not clean:
            clean = "cabinet"
        if not clean.lower().endswith(".xml"):
            clean += ".xml"
        return clean

    def _global_config_to_xml_string(self):
        cabinet_filename = (self.cabinet_xml_filename_hint or "").strip()
        if not cabinet_filename.lower().endswith(".xml"):
            cabinet_filename = self._sanitize_cabinet_filename_from_name()

        root = ET.Element(
            "GlobalConfig",
            {"xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance", "xmlns:xsd": "http://www.w3.org/2001/XMLSchema"},
        )
        self._write_xml_value(root, "DOFPath", "")
        self._write_xml_value(root, "CabinetConfigFilePattern", "{GlobalConfigDirectory}/" + cabinet_filename)
        self._write_xml_value(root, "EnableLogging", "true")
        self._write_xml_value(root, "ClearLogOnSessionStart", "true")
        self._write_xml_value(root, "LogFilePattern", "{GlobalConfigDirectory}/DirectOutput.log")

        clone = copy.deepcopy(root)
        tree = ET.ElementTree(clone)
        ET.indent(tree, space="  ")
        xml_txt = ET.tostring(clone, encoding="unicode")
        return "<?xml version=\"1.0\" encoding=\"utf-8\"?>\n" + xml_txt + "\n"

    def _save_global_config(self):
        default_name = "GlobalConfig_B2SServer.xml"
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save GlobalConfig_B2SServer.xml",
            default_name,
            "XML Files (*.xml)",
        )
        if not path:
            return
        xml_txt = self._global_config_to_xml_string()
        Path(path).write_text(xml_txt, encoding="utf-8")
        self.log_queue.put(f"Saved GlobalConfig XML: {path}")

    def _xml_to_string(self, root):
        clone = copy.deepcopy(root)
        tree = ET.ElementTree(clone)
        ET.indent(tree, space="  ")
        xml_txt = ET.tostring(clone, encoding="unicode")
        return "<?xml version=\"1.0\"?>\n" + xml_txt + "\n"

    def _show_arrangement_help(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("Ledstrip Arrangement Values")
        dlg.resize(980, 920)
        layout = QVBoxLayout(dlg)

        image_path = self._find_asset_image(
            [
                "ledstrip-arrangement-value.png",
                "ledstrip-arrangement-value.jpg",
                "ledstrip-arrangement-value.jpeg",
            ]
        )
        if image_path is None:
            for base in _runtime_roots():
                candidate = base / "assets" / "ledstrip-arrangement-value.png"
                if candidate.exists():
                    image_path = candidate
                    break
        if image_path is None:
            image_path = ASSETS_DIR / "ledstrip-arrangement-value.png"
        pixmap = QPixmap(str(image_path))
        if not pixmap.isNull():
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scaled = pixmap.scaled(
                int(pixmap.width() * 0.45),
                int(pixmap.height() * 0.45),
                Qt.KeepAspectRatio,
                Qt.SmoothTransformation,
            )
            overlay = QWidget()
            overlay.setMinimumSize(scaled.size())
            overlay.setMaximumSize(scaled.size())

            image_label = QLabel(overlay)
            image_label.setPixmap(scaled)
            image_label.setGeometry(0, 0, scaled.width(), scaled.height())

            single_direction = [
                "LeftRightTopDown",
                "LeftRightBottomUp",
                "RightLeftTopDown",
                "RightLeftBottomUp",
                "TopDownLeftRight",
                "TopDownRightLeft",
                "BottomUpLeftRight",
                "BottomUpRightLeft",
            ]
            alternating_direction = [
                "LeftRightAlternateTopDown",
                "LeftRightAlternateBottomUp",
                "RightLeftAlternateTopDown",
                "RightLeftAlternateBottomUp",
                "TopDownAlternateLeftRight",
                "TopDownAlternateRightLeft",
                "BottomUpAlternateLeftRight",
                "BottomUpAlternateRightLeft",
            ]

            scale_x = scaled.width() / float(pixmap.width())
            scale_y = scaled.height() / float(pixmap.height())
            left_btn_x = int(690 * scale_x)
            right_btn_x = int(1570 * scale_x)
            btn_w = 74
            btn_h = 30
            # Card bottoms in source image coordinates (for consistent per-row placement).
            row_bottoms = [317, 499, 681, 865, 1095, 1329, 1575, 1821]
            btn_bottom_margin = 8
            # Per-row upward shift to keep buttons clear of blue outlines.
            # Rows 1-2 need a lift, row 4 needs a slight lift, rows 5-8 need a bigger lift.
            row_up_shifts = [18, 18, 0, 10, 24, 24, 24, 24]
            btn_style = (
                "QPushButton {"
                "background-color: #111111;"
                "color: #ffffff;"
                "border: 2px solid #f2b400;"
                "border-radius: 5px;"
                "font-weight: 700;"
                "font-size: 12px;"
                "}"
                "QPushButton:hover {"
                "background-color: #222222;"
                "}"
            )

            for idx, name in enumerate(single_direction):
                extra_up = row_up_shifts[idx]
                y_src = row_bottoms[idx] - btn_bottom_margin - (btn_h // 2) - extra_up
                y = int(y_src * scale_y)
                btn = QPushButton("Use", overlay)
                btn.setToolTip(name)
                btn.setGeometry(left_btn_x, y - (btn_h // 2), btn_w, btn_h)
                btn.setStyleSheet(btn_style)
                btn.clicked.connect(lambda _checked=False, n=name: self._apply_arrangement_from_help(n, dlg))

            for idx, name in enumerate(alternating_direction):
                extra_up = row_up_shifts[idx]
                y_src = row_bottoms[idx] - btn_bottom_margin - (btn_h // 2) - extra_up
                y = int(y_src * scale_y)
                btn = QPushButton("Use", overlay)
                btn.setToolTip(name)
                btn.setGeometry(right_btn_x, y - (btn_h // 2), btn_w, btn_h)
                btn.setStyleSheet(btn_style)
                btn.clicked.connect(lambda _checked=False, n=name: self._apply_arrangement_from_help(n, dlg))

            scroll.setWidget(overlay)
            layout.addWidget(scroll, 1)
        else:
            viewer = QTextEdit()
            viewer.setReadOnly(True)
            viewer.setPlainText(f"Arrangement image not found:\n{image_path}")
            layout.addWidget(viewer, 1)

        btns = QDialogButtonBox(QDialogButtonBox.Close)
        btns.button(QDialogButtonBox.Close).clicked.connect(dlg.close)
        layout.addWidget(btns)
        dlg.exec()

    def _apply_arrangement_from_help(self, arrangement_name: str, dialog: QDialog):
        idx = self.strip_arrangement.findText(arrangement_name)
        if idx >= 0:
            self.strip_arrangement.setCurrentIndex(idx)
        else:
            self.strip_arrangement.setCurrentText(arrangement_name)
        dialog.accept()

    def _preview_xml_popup(self):
        xml_text = self._xml_to_string(self._config_to_xml_root())
        self.summary.setPlainText(xml_text)

        dlg = QDialog(self)
        dlg.setWindowTitle("cabinet.xml Preview")
        dlg.resize(980, 760)
        layout = QVBoxLayout(dlg)

        viewer = QTextEdit()
        viewer.setReadOnly(True)
        viewer.setPlainText(xml_text)
        layout.addWidget(viewer, 1)

        btns = QDialogButtonBox(QDialogButtonBox.Close)
        btns.rejected.connect(dlg.reject)
        btns.accepted.connect(dlg.accept)
        btns.button(QDialogButtonBox.Close).clicked.connect(dlg.close)
        layout.addWidget(btns)
        dlg.exec()

    def _generate_summary(self):
        self.summary.setPlainText(self._xml_to_string(self._config_to_xml_root()))


if __name__ == "__main__":
    app = QApplication([])
    app.setApplicationName(APP_TITLE)
    win = MainWindow()
    win.show()
    app.exec()
