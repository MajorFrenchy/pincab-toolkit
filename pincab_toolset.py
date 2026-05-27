#!/usr/bin/env python3
import copy
import contextlib
import ctypes
import fcntl
import glob
import codecs
import struct
import zlib
from array import array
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

from PySide6.QtCore import QEvent, QTimer, Qt
from PySide6.QtGui import QClipboard, QImageReader, QPixmap, QTransform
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
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTabWidget,
    QTextEdit,
    QGridLayout,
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
APP_STATE_PATH = Path.home() / ".local" / "share" / "pincab-toolset" / "app-state.json"
UI_REFRESH_TOKEN = "__UI_REFRESH__"
UI_PICO_FLASH_SUCCESS_TOKEN = "__UI_PICO_FLASH_SUCCESS__"
UI_PICO_FLASH_FAIL_PREFIX = "__UI_PICO_FLASH_FAIL__:"
UI_PICO_TITLE_PREFIX = "__UI_PICO_TITLE__:"
UI_SHOW_TEXT_DIALOG = "__UI_SHOW_TEXT_DIALOG__"
UI_SHOW_INFO_DIALOG = "__UI_SHOW_INFO_DIALOG__"
PINSCAPE_VENDOR_STATUS = {
    0: "OK",
    1: "ERR_FAILED",
    2: "ERR_TIMEOUT",
    3: "ERR_BAD_XFER_LEN",
    4: "ERR_USB_XFER_FAILED",
    5: "ERR_BAD_PARAMS",
    6: "ERR_BAD_CMD",
    7: "ERR_BAD_SUBCMD",
    8: "ERR_REPLY_MISMATCH",
    9: "ERR_CONFIG_TIMEOUT",
    10: "ERR_CONFIG_INVALID",
    11: "ERR_OUT_OF_BOUNDS",
    12: "ERR_NOT_READY",
    13: "ERR_EOF",
    14: "ERR_BAD_REQUEST_DATA",
    15: "ERR_BAD_REPLY_DATA",
    16: "ERR_NOT_FOUND",
    17: "ERR_RETRY_OK",
}
PINSCAPE_ROLE_CHOICES = [
    "",
    "Coin",
    "Enter",
    "Exit",
    "Fire",
    "Left Flipper",
    "Left Magna Save",
    "Night Mode",
    "Right Flipper",
    "Right Magna Save",
    "Select",
    "Start",
]
PINSCAPE_OUTPUT_CHOICES = sorted(
    [
        "",
        "Back Center",
        "Back Left",
        "Back Right",
        "Beacon",
        "Center Led Blue",
        "Center Led Green",
        "Center Led Red",
        "Chime 1",
        "Chime 2",
        "Chime 3",
        "Fan",
        "Gear Motor",
        "Knocker",
        "Left Flipper",
        "Left Led Blue",
        "Left Led Green",
        "Left Led Red",
        "Left Magna Save",
        "Left Slingshot",
        "Middle Center",
        "Middle Left",
        "Middle Right",
        "Out Left Led Blue",
        "Out Left Led Green",
        "Out Left Led Red",
        "Out Right Led Blue",
        "Out Right Led Green",
        "Out Right Led Red",
        "Right Flipper",
        "Right Led Blue",
        "Right Led Green",
        "Right Led Red",
        "Right Magna Save",
        "Right Slingshot",
        "Shaker Motor",
        "Strobe/Flasher",
    ],
    key=lambda s: (s == "", s.lower()),
)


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

GpioAsyncController = None
Ftdi = None
usb_core = None
usb_util = None
_pyftdi_import_attempted = False
_pyusb_import_attempted = False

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


def _ensure_pyftdi_loaded():
    global GpioAsyncController, Ftdi, _pyftdi_import_attempted
    if _pyftdi_import_attempted:
        return GpioAsyncController is not None and Ftdi is not None
    _pyftdi_import_attempted = True
    try:
        from pyftdi.gpio import GpioAsyncController as _GpioAsyncController
        from pyftdi.ftdi import Ftdi as _Ftdi
    except Exception:
        GpioAsyncController = None
        Ftdi = None
    else:
        GpioAsyncController = _GpioAsyncController
        Ftdi = _Ftdi
    return GpioAsyncController is not None and Ftdi is not None


def _ensure_pyusb_loaded():
    global usb_core, usb_util, _pyusb_import_attempted
    if _pyusb_import_attempted:
        return usb_core is not None and usb_util is not None
    _pyusb_import_attempted = True
    try:
        import usb.core as _usb_core
        import usb.util as _usb_util
    except Exception:
        usb_core = None
        usb_util = None
    else:
        usb_core = _usb_core
        usb_util = _usb_util
    return usb_core is not None and usb_util is not None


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
    filtered = [p for p in sorted(ports) if not any(x in p for x in ignore)]
    if sys.platform.startswith("linux"):
        filtered = [p for p in filtered if not ("/ttyS" in p and not os.access(p, os.R_OK | os.W_OK))]
    return filtered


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
        "/usr/bin/teensy_loader_cli",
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
        self.wemos_last_detected_port = ""
        self.ledwiz_detected_devices = []
        self.arnoz_detected_devices = []
        self.pico_detected_devices = []
        self.pico_port_buttons = []
        self.pinscape_detected_devices = []
        self.pinscape_port_buttons = []
        self.pinscape_port_label_combos = []
        self.pinscape_output_assignments = {}
        self.pinscape_port_count_value = 128
        self.pinscape_js_fd = None
        self.pinscape_js_path = ""
        self.pinscape_event_fd = None
        self.pinscape_event_path = ""
        self.pinscape_js_axes = 0
        self.pinscape_js_buttons = 0
        self.pinscape_js_axis_values = []
        self.pinscape_js_button_values = []
        self.pinscape_button_label_combos = []
        self.pinscape_input_assignments = {}
        self.pinscape_event_button_map = {}
        self.pinscape_input_debug_events_left = 0
        self.pinscape_scan_fds = []
        self.pinscape_scan_paths = {}
        self.pinscape_scan_failures = []
        self.pinscape_plunger_axis_min = 0
        self.pinscape_plunger_axis_max = 0
        self.pinscape_plunger_rest_value = None
        self.pinscape_plunger_max_delta = 0
        self.pico_input_descs = []
        self.pico_input_state_widgets = []
        self.pico_last_active_input_index = -1
        self.pico_input_prev_states = []
        self.pico_input_baseline_states = []
        self.pico_input_latched_index = -1
        self.pico_input_latch_release_count = 0
        # Number of consecutive "released" polls before clearing active popup info.
        # Keep this low so the display releases quickly after button-up.
        self.pico_input_release_polls_required = 2
        self.pico_toggle_source_keys = set()
        self.pico_input_popup_suppressed = False
        self.pico_input_popup = None
        self.pico_input_popup_label = None
        self.pico_plunger_calibrating = False
        self.pico_plunger_cal_min = 0
        self.pico_plunger_cal_max = 32767
        self.pico_plunger_has_cal = False
        self.pico_plunger_live_min = 0
        self.pico_plunger_live_max = 32767
        self.pico_plunger_live_initialized = False
        self.pico_plunger_query_available = True
        self.pico_plunger_last_error = ""
        self.pico_interactive_capture_action = None
        self.pico_interactive_last_states = []
        self.pico_interactive_bindings = {}
        self.pico_action_rows = {}
        self.pico_action_order = []
        self._pico_vendor_token = 0x4D500001
        self.ledwiz_profile_initialized = False
        self.active_flash_target = None
        self.cabinet_xml_filename_hint = "cabinet.xml"
        self.compact_size = (920, 600)
        self.sainsmart_size = (1180, 820)
        self.config_size = (1180, 820)
        self._sainsmart_ui_ready = False
        self._config_ui_ready = False
        self.log_popup = None
        self.log_popup_text = None
        self.arnoz_usb_out_disabled = False
        self.arnoz_cmd_remap_runtime = {}
        self.arnoz_serial_rx_buffer = bytearray()

        root = QWidget()
        self.setCentralWidget(root)
        main_layout = QVBoxLayout(root)

        header = QHBoxLayout()
        refresh_btn = QPushButton("Refresh")
        refresh_btn.clicked.connect(self.refresh_all)
        self.display_combo = QComboBox()
        self.display_combo.setMinimumContentsLength(26)
        self.display_combo.currentIndexChanged.connect(self._update_display_name_field)
        self.move_display_btn = QPushButton("Move to Display")
        self.move_display_btn.clicked.connect(self._move_to_selected_display)
        self.display_name_field = QLineEdit()
        self.display_name_field.setReadOnly(True)
        self.display_name_field.setMinimumWidth(240)
        self.copy_display_name_btn = QPushButton("Copy Name")
        self.copy_display_name_btn.clicked.connect(self._copy_selected_display_name)
        self.usb_details_btn = QPushButton("USB Details")
        self.usb_details_btn.clicked.connect(self._show_usb_device_details)
        self.toggle_logs_btn = QPushButton("Show Logs")
        self.toggle_logs_btn.clicked.connect(self._toggle_logs)
        self.close_btn = QPushButton("Close")
        self.close_btn.clicked.connect(self.close)
        header.addWidget(QLabel(f"<b>{APP_TITLE}</b>"))
        header.addSpacing(10)
        header.addWidget(QLabel("Display"))
        header.addWidget(self.display_combo)
        header.addWidget(self.move_display_btn)
        header.addWidget(self.display_name_field, 1)
        header.addWidget(self.copy_display_name_btn)
        header.addStretch(1)
        header.addWidget(self.usb_details_btn)
        header.addWidget(self.toggle_logs_btn)
        header.addWidget(refresh_btn)
        header.addWidget(self.close_btn)
        main_layout.addLayout(header)

        self.tabs = QTabWidget()
        self.tabs.currentChanged.connect(self._on_tab_changed)
        main_layout.addWidget(self.tabs, 1)

        self.wemos_tab = QWidget()
        self.teensy_tab = QWidget()
        self.ledwiz_tab = QWidget()
        self.pinscape_tab = QWidget()
        self.pico_tab = QWidget()
        self.arnoz_tab = QWidget()
        self.sainsmart_tab = QWidget()
        self.config_tab = QWidget()
        self.about_tab = QWidget()
        self.tabs.addTab(self.wemos_tab, "Wemos Flasher")
        self.tabs.addTab(self.teensy_tab, "Teensy Flasher")
        self.tabs.addTab(self.ledwiz_tab, "LEDWiz")
        self.tabs.addTab(self.pinscape_tab, "Pinscape")
        self.tabs.addTab(self.pico_tab, "Pico")
        self.tabs.addTab(self.arnoz_tab, "Arnoz")
        self.tabs.addTab(self.sainsmart_tab, "Sainsmart")
        self.tabs.addTab(self.config_tab, "Cabinet Configurator")
        self.tabs.addTab(self.about_tab, "About")

        self._build_wemos_ui()
        self._build_teensy_ui()
        self._build_ledwiz_ui()
        self._build_pinscape_ui()
        self._build_pico_ui()
        self._build_arnoz_ui()
        self._build_about_ui()
        QTimer.singleShot(0, self._build_deferred_uis)

        self.log_wrap = QWidget()
        log_layout = QVBoxLayout(self.log_wrap)
        log_layout.setContentsMargins(0, 0, 0, 0)
        log_layout.addWidget(QLabel("Logs"))
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(90)
        log_layout.addWidget(self.log)
        log_btn_row = QHBoxLayout()
        log_btn_row.addWidget(self._make_copy_button(lambda: self.log.toPlainText(), "live log"))
        log_btn_row.addStretch(1)
        log_layout.addLayout(log_btn_row)
        self.log_wrap.setVisible(False)
        main_layout.addWidget(self.log_wrap)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._drain_log_queue)
        self.timer.start(120)

        self.pinscape_input_timer = QTimer(self)
        self.pinscape_input_timer.timeout.connect(self._poll_pinscape_input_states)
        self.pinscape_scan_timer = QTimer(self)
        self.pinscape_scan_timer.timeout.connect(self._poll_pinscape_input_scan)

        self.pico_input_timer = QTimer(self)
        self.pico_input_timer.timeout.connect(self._poll_pico_input_states)

        app = QApplication.instance()
        if app is not None:
            with contextlib.suppress(Exception):
                app.screenAdded.connect(lambda *_args: self._refresh_display_selector())
            with contextlib.suppress(Exception):
                app.screenRemoved.connect(lambda *_args: self._refresh_display_selector())

        QTimer.singleShot(0, self.refresh_all)
        QTimer.singleShot(0, self._refresh_display_selector)

    def _build_deferred_uis(self):
        if not self._sainsmart_ui_ready:
            self._build_sainsmart_ui()
            self._sainsmart_ui_ready = True
        if not self._config_ui_ready:
            self._build_config_ui()
            self._config_ui_ready = True

    def _toggle_logs(self):
        self._open_log_window()

    def _open_log_window(self):
        if self.log_popup is not None and self.log_popup.isVisible():
            self.log_popup.raise_()
            self.log_popup.activateWindow()
            return

        dlg = QDialog(self)
        dlg.setWindowTitle(f"{APP_TITLE} - Live Log")
        dlg.resize(1280, 820)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(8)

        txt = QTextEdit()
        txt.setReadOnly(True)
        txt.setLineWrapMode(QTextEdit.NoWrap)
        txt.setPlainText(self.log.toPlainText() if hasattr(self, "log") else "")
        lay.addWidget(txt, 1)

        btn_row = QHBoxLayout()
        btn_row.addWidget(self._make_copy_button(lambda: txt.toPlainText(), "log window"))
        clear_btn = QPushButton("Clear Log")
        close_btn = QPushButton("Close")
        clear_btn.clicked.connect(self._clear_pico_logs)
        close_btn.clicked.connect(dlg.close)
        btn_row.addWidget(clear_btn)
        btn_row.addStretch(1)
        btn_row.addWidget(close_btn)
        lay.addLayout(btn_row)

        self.log_popup = dlg
        self.log_popup_text = txt
        dlg.finished.connect(self._on_log_window_closed)
        dlg.show()

    def _on_log_window_closed(self, _result=0):
        self.log_popup = None
        self.log_popup_text = None

    def _copy_text_to_clipboard(self, text: str, context: str = "text"):
        cb = QApplication.clipboard()
        txt = str(text or "")
        copied = False
        with contextlib.suppress(Exception):
            cb.setText(txt, QClipboard.Mode.Clipboard)
            copied = True
        with contextlib.suppress(Exception):
            cb.setText(txt, QClipboard.Mode.Selection)
            copied = True
        with contextlib.suppress(Exception):
            QApplication.processEvents()

        # Qt clipboard can be unreliable across X11/Wayland terminal setups, so
        # try the common Linux clipboard tools as a fallback.
        for cmd in (["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]):
            if shutil.which(cmd[0]) is None:
                continue
            try:
                subprocess.run(cmd, input=txt, text=True, check=True)
                copied = True
                break
            except Exception:
                continue

        if copied:
            self.log_queue.put(f"Copied {context} to clipboard.")
        else:
            self.log_queue.put(f"Could not copy {context} to clipboard.")

    def _make_copy_button(self, getter, context: str = "text", label: str = "Copy All"):
        btn = QPushButton(label)
        btn.clicked.connect(lambda: self._copy_text_to_clipboard(getter(), context))
        return btn

    def _on_tab_changed(self, idx: int):
        tab_name = self.tabs.tabText(idx)
        if tab_name == "Sainsmart" and not self._sainsmart_ui_ready:
            self._build_sainsmart_ui()
            self._sainsmart_ui_ready = True
        elif tab_name == "Cabinet Configurator" and not self._config_ui_ready:
            self._build_config_ui()
            self._config_ui_ready = True

        # Keep all tabs in fullscreen mode.
        if not self.isFullScreen():
            self.showFullScreen()

    def _all_screens(self):
        app = QApplication.instance()
        return app.screens() if app is not None else []

    def _current_screen(self):
        handle = self.windowHandle()
        if handle is not None and handle.screen() is not None:
            return handle.screen()
        app = QApplication.instance()
        if app is not None and app.primaryScreen() is not None:
            return app.primaryScreen()
        screens = self._all_screens()
        return screens[0] if screens else None

    def _screen_device_name(self, screen, index: int = 0) -> str:
        if screen is None:
            return f"Display {index + 1}"
        name = (screen.name() or "").strip()
        if name:
            return name
        model = ""
        manufacturer = ""
        with contextlib.suppress(Exception):
            model = (screen.model() or "").strip()
        with contextlib.suppress(Exception):
            manufacturer = (screen.manufacturer() or "").strip()
        return " ".join(part for part in (manufacturer, model) if part).strip() or f"Display {index + 1}"

    def _screen_label_text(self, screen, index: int) -> str:
        geom = screen.geometry()
        device_name = self._screen_device_name(screen, index)
        return f"{index + 1}. {device_name} ({geom.width()}x{geom.height()} at {geom.x()},{geom.y()})"

    def _refresh_display_selector(self):
        if not hasattr(self, "display_combo"):
            return
        screens = self._all_screens()
        current = self._current_screen()
        self.display_combo.blockSignals(True)
        self.display_combo.clear()
        for idx, screen in enumerate(screens):
            self.display_combo.addItem(self._screen_label_text(screen, idx), screen)
        if screens:
            selected_idx = screens.index(current) if current in screens else 0
            self.display_combo.setCurrentIndex(selected_idx)
        self.display_combo.blockSignals(False)
        self._update_display_name_field()

    def _selected_display_screen(self):
        screen = self.display_combo.currentData() if hasattr(self, "display_combo") else None
        if screen is not None:
            return screen
        screens = self._all_screens()
        return screens[0] if screens else None

    def _update_display_name_field(self):
        if not hasattr(self, "display_name_field"):
            return
        screen = self._selected_display_screen()
        if screen is None:
            self.display_name_field.setText("(no display detected)")
            return
        idx = self._all_screens().index(screen) if screen in self._all_screens() else 0
        self.display_name_field.setText(self._screen_device_name(screen, idx))

    def _move_to_selected_display(self):
        screen = self._selected_display_screen()
        if screen is None:
            QMessageBox.warning(self, "Move to Display", "No display is currently available.")
            return
        _show_window_on_screen(self, screen)
        screens = self._all_screens()
        screen_index = screens.index(screen) if screen in screens else 0
        state = _load_app_state()
        state["startup_screen"] = _screen_state_payload(screen, screen_index)
        _save_app_state(state)
        self._refresh_display_selector()
        self.log_queue.put(f"Moved app to display: {self.display_name_field.text().strip() or '(unknown)'}")

    def _copy_selected_display_name(self):
        name = self.display_name_field.text().strip()
        self._copy_text_to_clipboard(name, "display name")

    def _udev_rule_dir(self):
        path = Path.home() / ".local" / "share" / "pincab-toolset" / "udev"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _udev_slug(self, text: str):
        slug = re.sub(r"[^a-z0-9]+", "-", str(text or "").strip().lower()).strip("-")
        return slug or "device"

    def _find_serial_port_detail(self, port: str):
        target = str(port or "").strip()
        if not target:
            return None
        for detail in self._collect_serial_port_details():
            if str(detail.get("device", "")).strip() == target:
                return detail
        return None

    def _build_udev_rule_text(self, name: str, vendor: int | None = None, product: int | None = None, serial: str = "", subsystems=None):
        subsystems = list(subsystems or [])
        serial_norm = str(serial or "").strip()
        lines = [f"# Pincab Toolset udev rule for {name}"]
        if vendor is None or product is None:
            raise RuntimeError("Device VID/PID is required to create a udev rule.")
        vid = f"{int(vendor) & 0xFFFF:04x}"
        pid = f"{int(product) & 0xFFFF:04x}"
        serial_clause = f', ATTRS{{serial}}=="{serial_norm}"' if serial_norm and serial_norm.lower() != "unknown" else ""
        for subsystem in subsystems:
            if subsystem == "usb":
                lines.append(
                    f'SUBSYSTEM=="usb", ATTR{{idVendor}}=="{vid}", ATTR{{idProduct}}=="{pid}"{serial_clause}, MODE="0666", TAG+="uaccess"'
                )
            elif subsystem == "tty":
                lines.append(
                    f'SUBSYSTEM=="tty", ATTRS{{idVendor}}=="{vid}", ATTRS{{idProduct}}=="{pid}"{serial_clause}, MODE="0666", TAG+="uaccess"'
                )
            elif subsystem == "hidraw":
                lines.append(
                    f'SUBSYSTEM=="hidraw", ATTRS{{idVendor}}=="{vid}", ATTRS{{idProduct}}=="{pid}"{serial_clause}, MODE="0666", TAG+="uaccess"'
                )
        return "\n".join(lines) + "\n"

    def _write_udev_rule_file(self, display_name: str, rule_text: str, show_dialog: bool = True):
        out_path = self._udev_rule_dir() / f"99-pincab-{self._udev_slug(display_name)}.rules"
        out_path.write_text(rule_text, encoding="utf-8")
        install_cmd = (
            f"sudo cp '{out_path}' /etc/udev/rules.d/ && "
            "sudo udevadm control --reload-rules && sudo udevadm trigger"
        )
        if show_dialog:
            dlg = QDialog(self)
            dlg.setWindowTitle("Create Udev Rule")
            dlg.resize(860, 620)
            layout = QVBoxLayout(dlg)

            summary = QLabel(
                f"Udev rule written to:\n{out_path}\n\n"
                "The rule file was created locally. You still need to run the install command below "
                "to copy it into /etc/udev/rules.d and reload udev."
            )
            summary.setWordWrap(True)
            layout.addWidget(summary)

            cmd_box = QTextEdit()
            cmd_box.setReadOnly(True)
            cmd_box.setMaximumHeight(90)
            cmd_box.setPlainText(install_cmd)
            layout.addWidget(cmd_box)

            rule_box = QTextEdit()
            rule_box.setReadOnly(True)
            rule_box.setPlainText(rule_text)
            layout.addWidget(rule_box, 1)

            btn_row = QHBoxLayout()
            btn_row.addWidget(self._make_copy_button(lambda: install_cmd, "udev install command", label="Copy Install Command"))
            btn_row.addStretch(1)
            close_btns = QDialogButtonBox(QDialogButtonBox.Close)
            close_btns.rejected.connect(dlg.reject)
            close_btns.accepted.connect(dlg.accept)
            close_btns.button(QDialogButtonBox.Close).clicked.connect(dlg.close)
            btn_row.addWidget(close_btns)
            layout.addLayout(btn_row)
            dlg.exec()
        self.log_queue.put(f"Udev rule written: {out_path}")
        return out_path, install_cmd

    def _create_udev_rule_for_usb_device(self, display_name: str, dev: dict, hid: bool = False, tty: bool = False):
        if not isinstance(dev, dict):
            raise RuntimeError("No detected USB device is selected.")
        vendor = self._usb_id_to_int(dev.get("vendor", ""), 0)
        product = self._usb_id_to_int(dev.get("product", ""), 0)
        if vendor <= 0 or product <= 0:
            raise RuntimeError("Selected device does not expose a valid USB VID/PID.")
        subsystems = ["usb"]
        if hid:
            subsystems.append("hidraw")
        if tty:
            subsystems.append("tty")
        rule_text = self._build_udev_rule_text(
            display_name,
            vendor=vendor,
            product=product,
            serial=str(dev.get("serial", "") or "").strip(),
            subsystems=subsystems,
        )
        self._write_udev_rule_file(display_name, rule_text)

    def _create_udev_rule_for_serial_port(self, display_name: str, port: str):
        detail = self._find_serial_port_detail(port)
        if not detail:
            raise RuntimeError(f"Serial port details not found for {port}. Detect the device first.")
        vendor = detail.get("vid", None)
        product = detail.get("pid", None)
        if vendor is None or product is None:
            raise RuntimeError(f"Serial port {port} does not expose VID/PID details in this runtime.")
        rule_text = self._build_udev_rule_text(
            display_name,
            vendor=int(vendor),
            product=int(product),
            serial=str(detail.get("serial", "") or "").strip(),
            subsystems=["usb", "tty"],
        )
        self._write_udev_rule_file(display_name, rule_text)

    def _show_usb_device_details(self):
        devices = self._collect_usb_devices_by_tokens()
        ports = serial_ports()
        port_details = self._collect_serial_port_details()
        lines = [
            "USB Device Details",
            "",
            f"Detected USB devices with IDs: {len(devices)}",
            f"Detected serial ports (/dev/cu.*): {len(ports)}",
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
                matched = self._match_serial_port_for_device(dev, port_details)
                matched_ports = [matched] if matched else []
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
        btn_row = QHBoxLayout()
        btn_row.addWidget(self._make_copy_button(lambda: viewer.toPlainText(), "USB device details"))
        btn_row.addStretch(1)
        btns = QDialogButtonBox(QDialogButtonBox.Close)
        btns.button(QDialogButtonBox.Close).clicked.connect(dlg.close)
        btn_row.addWidget(btns)
        layout.addLayout(btn_row)
        dlg.exec()

    def _create_tab_layout(
        self,
        tab_widget: QWidget,
        title: str,
        subtitle: str,
        image_keyword: str,
        image_candidates=None,
        image_scale: float = 1.0,
        image_fit_mode: str = "cover",
    ):
        layout = QVBoxLayout(tab_widget)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        header = QWidget()
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(10, 8, 10, 8)
        header_layout.setSpacing(12)

        text_wrap = QWidget()
        text_layout = QVBoxLayout(text_wrap)
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.setSpacing(2)

        title_lbl = QLabel(title)
        title_lbl.setStyleSheet("font-size: 20px; font-weight: 700;")
        subtitle_lbl = QLabel(subtitle)
        subtitle_lbl.setStyleSheet("color: #aeb7c2;")
        subtitle_lbl.setWordWrap(True)

        text_layout.addWidget(title_lbl)
        text_layout.addWidget(subtitle_lbl)

        image_lbl = QLabel()
        image_lbl.setFixedSize(110, 66)
        image_lbl.setAlignment(Qt.AlignCenter)
        image_lbl.setWordWrap(True)
        image_lbl.setStyleSheet("border: 1px solid #666; background: #2d2d2d; color: #e8e8e8; border-radius: 6px;")
        image_path = None
        if image_candidates:
            image_path = self._find_asset_image(image_candidates)
        if image_path is None:
            image_path = self._find_asset_image_by_keyword(image_keyword)
        self._set_preview_image(
            image_lbl,
            [image_path.name] if image_path else [],
            title,
            fit_mode=image_fit_mode,
            image_scale=image_scale,
        )

        header_layout.addWidget(text_wrap, 1)
        header_layout.addWidget(image_lbl, 0, Qt.AlignTop)

        header.setStyleSheet("background: #23272e; border: 1px solid #3b424d; border-radius: 8px;")
        layout.addWidget(header)
        return layout

    def _build_wemos_ui(self):
        layout = self._create_tab_layout(
            self.wemos_tab,
            "Wemos Flasher",
            "Flash ESP firmware and verify connected Wemos devices.",
            "wemos",
            ["wemospreview.png", "wemos-board.png", "wemos.jpg", "wemos.png"],
        )

        row = QHBoxLayout()
        row.addWidget(QLabel("Serial Port"))
        self.wemos_port = QComboBox()
        self.wemos_detect_btn = QPushButton("Detect")
        self.wemos_detect_btn.clicked.connect(self._detect_wemos_port)
        self.wemos_udev_btn = QPushButton("Create Udev Rule")
        self.wemos_udev_btn.clicked.connect(self._create_wemos_udev_rule)
        row.addWidget(self.wemos_port, 1)
        row.addWidget(self.wemos_detect_btn)
        row.addWidget(self.wemos_udev_btn)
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
        self.wemos_chase_btn = QPushButton("Chase Test")
        self.wemos_chase_btn.clicked.connect(self.run_wemos_chase_test)
        wemos_info_layout.addWidget(self.wemos_chase_btn)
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
        wemos_btn_row = QHBoxLayout()
        wemos_btn_row.addWidget(self._make_copy_button(lambda: self.wemos_log.toPlainText(), "Wemos log"))
        wemos_btn_row.addStretch(1)
        layout.addLayout(wemos_btn_row)
        self._update_wemos_preview()

    def _build_teensy_ui(self):
        layout = self._create_tab_layout(
            self.teensy_tab,
            "Teensy Flasher",
            "Program Teensy firmware and inspect board connection details.",
            "teensy",
            ["Teensypreview.png", "teensy40-board.png", "teensy.png"],
        )

        row = QHBoxLayout()
        row.addWidget(QLabel("Serial Port"))
        self.teensy_port = QComboBox()
        self.teensy_port.setEditable(True)
        self.teensy_detect_btn = QPushButton("Detect")
        self.teensy_detect_btn.clicked.connect(self._detect_teensy_port)
        self.teensy_udev_btn = QPushButton("Create Udev Rule")
        self.teensy_udev_btn.clicked.connect(self._create_teensy_udev_rule)
        row.addWidget(self.teensy_port, 1)
        row.addWidget(self.teensy_detect_btn)
        row.addWidget(self.teensy_udev_btn)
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

        self.teensy_save_state = QCheckBox("Save state for cabinet.xml")
        self.teensy_save_state.setChecked(False)
        layout.addWidget(self.teensy_save_state)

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
        teensy_btn_row = QHBoxLayout()
        teensy_btn_row.addWidget(self._make_copy_button(lambda: self.teensy_log.toPlainText(), "Teensy log"))
        teensy_btn_row.addStretch(1)
        layout.addLayout(teensy_btn_row)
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

    def _set_preview_image(
        self,
        label: QLabel,
        image_candidates,
        fallback_text: str,
        rotate_degrees: int = 0,
        fit_mode: str = "contain",
        image_scale: float = 1.0,
    ):
        path = self._find_asset_image(image_candidates)
        pix = QPixmap()
        if path:
            try:
                reader = QImageReader(str(path))
                reader.setAutoTransform(True)
                img = reader.read()
                if not img.isNull():
                    pix = QPixmap.fromImage(img)
                else:
                    pix = QPixmap(str(path))
            except Exception:
                pix = QPixmap(str(path))
        if pix.isNull():
            label.setPixmap(QPixmap())
            label.setText(f"{fallback_text}\n(add image in assets/)")
            return
        if rotate_degrees:
            t = QTransform()
            t.rotate(int(rotate_degrees))
            pix = pix.transformed(t, Qt.SmoothTransformation)

        target_w = max(1, label.width() - 8)
        target_h = max(1, label.height() - 8)
        scale = max(0.2, min(1.0, float(image_scale)))
        draw_w = max(1, int(target_w * scale))
        draw_h = max(1, int(target_h * scale))
        aspect_mode = Qt.KeepAspectRatioByExpanding if fit_mode == "cover" else Qt.KeepAspectRatio
        scaled = pix.scaled(draw_w, draw_h, aspect_mode, Qt.SmoothTransformation)
        if fit_mode == "cover" and (scaled.width() > draw_w or scaled.height() > draw_h):
            crop_x = max(0, (scaled.width() - draw_w) // 2)
            crop_y = max(0, (scaled.height() - draw_h) // 2)
            scaled = scaled.copy(crop_x, crop_y, draw_w, draw_h)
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
        _ensure_pyftdi_loaded()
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
        burst_count = 1
        burst_total_ms = 5000
        burst_on_ms = 20
        active_low = bool(self.sain_active_low.isChecked())

        devices = self._collect_usb_devices_by_tokens(["sainsmart", "ftdi", "0x0403", "0x6001"])
        if not devices:
            msg = "No FTDI/Sainsmart USB devices detected."
            self.log_queue.put(msg)
            QMessageBox.warning(self, "Sainsmart Output Test", msg)
            return

        _ensure_pyftdi_loaded()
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
        # Pull serials from PyFtdi in case system_profiler does not report it reliably.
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
            f'Testing port on port "{port}" sending 1 pulse over 5 seconds.\n'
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
                # macOS system_profiler can omit serial while PyFtdi still reports it.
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

    def _build_ledwiz_ui(self):
        layout = self._create_tab_layout(
            self.ledwiz_tab,
            "LEDWiz Tools",
            "Detect LEDWiz-compatible USB devices and test output ports.",
            "ledwiz",
            ["tab-ledwiz.png", "ledwiz.jpg", "ledwiz.png", "dev4-ledwiz.jpg"],
        )

        detect_box = QGroupBox("LEDWiz USB Detection")
        detect_layout = QVBoxLayout(detect_box)
        detect_row = QHBoxLayout()
        self.ledwiz_detect_btn = QPushButton("Detect LEDWiz USB")
        self.ledwiz_detect_btn.clicked.connect(self._detect_ledwiz_devices)
        self.ledwiz_udev_btn = QPushButton("Create Udev Rule")
        self.ledwiz_udev_btn.clicked.connect(self._create_ledwiz_udev_rule)
        self.ledwiz_detect_status = QLabel("Not Detected")
        self._set_detect_status(self.ledwiz_detect_status, "Not Detected", False)
        detect_row.addWidget(self.ledwiz_detect_btn)
        detect_row.addWidget(self.ledwiz_udev_btn)
        detect_row.addWidget(self.ledwiz_detect_status)
        detect_row.addStretch(1)
        detect_layout.addLayout(detect_row)

        self.ledwiz_device_combo = QComboBox()
        self.ledwiz_device_combo.setMinimumContentsLength(48)
        detect_layout.addWidget(self.ledwiz_device_combo)

        self.ledwiz_info = QTextEdit()
        self.ledwiz_info.setReadOnly(True)
        self.ledwiz_info.setMinimumHeight(140)
        detect_layout.addWidget(self.ledwiz_info, 1)
        ledwiz_copy_row = QHBoxLayout()
        ledwiz_copy_row.addWidget(self._make_copy_button(lambda: self.ledwiz_info.toPlainText(), "LEDWiz info"))
        ledwiz_copy_row.addStretch(1)
        detect_layout.addLayout(ledwiz_copy_row)
        layout.addWidget(detect_box)

        test_box = QGroupBox("Output Test (32 Ports)")
        test_layout = QVBoxLayout(test_box)

        pulse_row = QHBoxLayout()
        self.ledwiz_pulse_ms = QSpinBox()
        self.ledwiz_pulse_ms.setRange(20, 5000)
        self.ledwiz_pulse_ms.setValue(350)
        pulse_row.addWidget(QLabel("Pulse (ms)"))
        pulse_row.addWidget(self.ledwiz_pulse_ms)
        pulse_row.addStretch(1)
        test_layout.addLayout(pulse_row)

        for row_idx in range(4):
            row = QHBoxLayout()
            row.setSpacing(4)
            for col_idx in range(8):
                port = row_idx * 8 + col_idx + 1
                btn = QPushButton(f"Port {port}")
                btn.setToolTip(f"Pulse LEDWiz output port {port}")
                btn.clicked.connect(lambda _checked=False, n=port: self._test_ledwiz_output_port(n))
                row.addWidget(btn)
            row.addStretch(1)
            test_layout.addLayout(row)
        layout.addWidget(test_box, 1)

        note = QLabel(
            "This test tab sends USB HID output reports to the selected LEDWiz-like device. "
            "If your board uses a different report format, detection still works but output writes may fail."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        self._build_pico_interactive_rows()
        layout.addStretch(1)

    def _build_pico_ui(self):
        layout = self._create_tab_layout(
            self.pico_tab,
            "Pinscape Pico",
            "Detect Pico devices, test outputs, and manage interactive input mapping.",
            "pico",
            ["tab-pico.png", "pico.jpg", "pico.png", "pinscape-pico.jpg"],
        )

        body_scroll = QScrollArea()
        body_scroll.setWidgetResizable(True)
        layout.addWidget(body_scroll, 1)
        body = QWidget()
        body_scroll.setWidget(body)
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(10)

        detect_box = QGroupBox("Raspberry Pi Pico USB Detection")
        detect_layout = QVBoxLayout(detect_box)
        detect_row = QHBoxLayout()
        self.pico_detect_btn = QPushButton("Detect Pico USB")
        self.pico_detect_btn.clicked.connect(self._detect_pico_devices)
        self.pico_udev_btn = QPushButton("Create Udev Rule")
        self.pico_udev_btn.clicked.connect(self._create_pico_udev_rule)
        self.pico_detect_status = QLabel("Not Detected")
        self._set_detect_status(self.pico_detect_status, "Not Detected", False)
        detect_row.addWidget(self.pico_detect_btn)
        detect_row.addWidget(self.pico_udev_btn)
        detect_row.addWidget(self.pico_detect_status)
        detect_row.addStretch(1)
        detect_layout.addLayout(detect_row)

        self.pico_device_combo = QComboBox()
        self.pico_device_combo.setMinimumContentsLength(48)
        detect_layout.addWidget(self.pico_device_combo)

        self.pico_detect_summary = QLabel("No devices loaded.")
        self.pico_detect_summary.setStyleSheet("color: #9aa4b2;")
        detect_layout.addWidget(self.pico_detect_summary)
        body_layout.addWidget(detect_box)

        test_box = QGroupBox("Output Test")
        test_box.setMaximumHeight(470)
        test_layout = QVBoxLayout(test_box)

        controls_row = QHBoxLayout()
        self.pico_protocol = QComboBox()
        self.pico_protocol.addItems(["Pinscape HID (Advanced)"])
        self.pico_protocol.setCurrentText("Pinscape HID (Advanced)")

        self.pico_baud = QSpinBox()
        self.pico_baud.setRange(1200, 4000000)
        self.pico_baud.setValue(115200)
        controls_row.addWidget(QLabel("Baud"))
        controls_row.addWidget(self.pico_baud)

        self.pico_port_count = QSpinBox()
        self.pico_port_count.setRange(1, 128)
        self.pico_port_count.setValue(32)
        self.pico_port_count.valueChanged.connect(self._refresh_pico_port_buttons)
        controls_row.addWidget(QLabel("Ports"))
        controls_row.addWidget(self.pico_port_count)

        self.pico_pulse_ms = QSpinBox()
        self.pico_pulse_ms.setRange(20, 5000)
        self.pico_pulse_ms.setValue(250)
        controls_row.addWidget(QLabel("Pulse (ms)"))
        controls_row.addWidget(self.pico_pulse_ms)
        controls_row.addStretch(1)
        test_layout.addLayout(controls_row)

        self.pico_cmd_row_wrap = QWidget()
        cmd_row = QHBoxLayout(self.pico_cmd_row_wrap)
        cmd_row.setContentsMargins(0, 0, 0, 0)
        self.pico_cmd_on = QLineEdit("P{port}=1\\n")
        self.pico_cmd_off = QLineEdit("P{port}=0\\n")
        cmd_row.addWidget(QLabel("ON cmd"))
        cmd_row.addWidget(self.pico_cmd_on, 1)
        cmd_row.addWidget(QLabel("OFF cmd"))
        cmd_row.addWidget(self.pico_cmd_off, 1)
        test_layout.addWidget(self.pico_cmd_row_wrap)
        self.pico_cmd_row_wrap.setVisible(False)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.pico_ports_wrap = QWidget()
        self.pico_ports_layout = QVBoxLayout(self.pico_ports_wrap)
        self.pico_ports_layout.setContentsMargins(0, 0, 0, 0)
        self.pico_ports_layout.setSpacing(4)
        scroll.setWidget(self.pico_ports_wrap)
        test_layout.addWidget(scroll, 1)

        body_layout.addWidget(test_box)
        self._refresh_pico_port_buttons()

        input_box = QGroupBox("Input Tester")
        input_layout = QVBoxLayout(input_box)
        input_row = QHBoxLayout()
        self.pico_input_start_btn = QPushButton("Test Button Input")
        self.pico_input_start_btn.clicked.connect(self._start_pico_input_test)
        input_row.addWidget(self.pico_input_start_btn)
        self.pico_input_status = QLabel("Not running")
        input_row.addWidget(self.pico_input_status)
        self.pico_plunger_send_btn = QPushButton("Send To Pico")
        self.pico_plunger_send_btn.clicked.connect(self._send_pico_plunger_calibration_to_device)
        input_row.addWidget(self.pico_plunger_send_btn)
        self.pico_btncfg_wizard_btn = QPushButton("Button Config Wizard")
        self.pico_btncfg_wizard_btn.clicked.connect(self._open_pico_button_config_wizard)
        input_row.addWidget(self.pico_btncfg_wizard_btn)
        input_row.addStretch(1)
        input_layout.addLayout(input_row)

        plunger_row = QHBoxLayout()
        plunger_row.addWidget(QLabel("Plunger Pull"))
        self.pico_plunger_bar = QProgressBar()
        self.pico_plunger_bar.setRange(0, 100)
        self.pico_plunger_bar.setValue(0)
        self.pico_plunger_bar.setFormat("%p%")
        self.pico_plunger_bar.setMinimumHeight(18)
        plunger_row.addWidget(self.pico_plunger_bar, 1)
        self.pico_plunger_value = QLabel("0%")
        plunger_row.addWidget(self.pico_plunger_value)
        input_layout.addLayout(plunger_row)

        plunger_cal_row = QHBoxLayout()
        self.pico_plunger_cal_start_btn = QPushButton("Calibrate Plunger")
        self.pico_plunger_cal_start_btn.clicked.connect(self._start_pico_plunger_calibration)
        plunger_cal_row.addWidget(self.pico_plunger_cal_start_btn)
        self.pico_plunger_cal_apply_btn = QPushButton("Apply Calibration")
        self.pico_plunger_cal_apply_btn.clicked.connect(self._apply_pico_plunger_calibration)
        plunger_cal_row.addWidget(self.pico_plunger_cal_apply_btn)
        self.pico_plunger_cal_reset_btn = QPushButton("Reset Calibration")
        self.pico_plunger_cal_reset_btn.clicked.connect(self._reset_pico_plunger_calibration)
        plunger_cal_row.addWidget(self.pico_plunger_cal_reset_btn)
        self.pico_plunger_cal_status = QLabel("Not calibrated")
        self.pico_plunger_cal_status.setStyleSheet("color:#9aa4b2;")
        plunger_cal_row.addWidget(self.pico_plunger_cal_status)
        plunger_cal_row.addStretch(1)
        input_layout.addLayout(plunger_cal_row)

        self.pico_plunger_help_label = QLabel(
            "Plunger guidance: click Calibrate Plunger, pull and release twice, then click Apply Calibration."
        )
        self.pico_plunger_help_label.setWordWrap(True)
        self.pico_plunger_help_label.setStyleSheet("color:#9aa4b2;")
        input_layout.addWidget(self.pico_plunger_help_label)

        self.pico_input_scroll = QScrollArea()
        self.pico_input_scroll.setWidgetResizable(True)
        self.pico_input_scroll.setMinimumHeight(240)
        self.pico_input_wrap = QWidget()
        self.pico_input_layout = QVBoxLayout(self.pico_input_wrap)
        self.pico_input_layout.setContentsMargins(0, 0, 0, 0)
        self.pico_input_layout.setSpacing(4)
        self.pico_input_scroll.setWidget(self.pico_input_wrap)
        self.pico_input_scroll.setVisible(False)
        input_layout.addWidget(self.pico_input_scroll, 1)
        self.pico_input_popup_hint = QLabel("Active input is shown in the popup window while test is running.")
        self.pico_input_popup_hint.setStyleSheet("color:#9aa4b2;")
        input_layout.addWidget(self.pico_input_popup_hint)
        bind_box = QGroupBox("Interactive Button Config")
        bind_layout = QVBoxLayout(bind_box)
        bind_top = QHBoxLayout()
        self.pico_bind_load_btn = QPushButton("Load Defaults")
        self.pico_bind_load_btn.clicked.connect(self._load_pico_interactive_defaults)
        bind_top.addWidget(self.pico_bind_load_btn)
        self.pico_bind_start_btn = QPushButton("Start Capture")
        self.pico_bind_start_btn.clicked.connect(self._start_pico_interactive_capture)
        bind_top.addWidget(self.pico_bind_start_btn)
        self.pico_bind_stop_btn = QPushButton("Stop Capture")
        self.pico_bind_stop_btn.clicked.connect(self._stop_pico_interactive_capture)
        bind_top.addWidget(self.pico_bind_stop_btn)
        self.pico_bind_apply_btn = QPushButton("Apply To JSON")
        self.pico_bind_apply_btn.clicked.connect(self._apply_pico_interactive_bindings_to_json)
        bind_top.addWidget(self.pico_bind_apply_btn)
        self.pico_bind_send_btn = QPushButton("Apply + Send Config")
        self.pico_bind_send_btn.clicked.connect(self._apply_and_send_pico_interactive_bindings)
        bind_top.addWidget(self.pico_bind_send_btn)
        bind_top.addStretch(1)
        bind_layout.addLayout(bind_top)
        self.pico_bind_status = QLabel("Click Load Defaults, then Capture for an action and press a cabinet button.")
        self.pico_bind_status.setStyleSheet("color:#9aa4b2;")
        bind_layout.addWidget(self.pico_bind_status)
        self.pico_bind_scroll = QScrollArea()
        self.pico_bind_scroll.setWidgetResizable(True)
        self.pico_bind_scroll.setMinimumHeight(170)
        self.pico_bind_wrap = QWidget()
        self.pico_bind_rows_layout = QVBoxLayout(self.pico_bind_wrap)
        self.pico_bind_rows_layout.setContentsMargins(0, 0, 0, 0)
        self.pico_bind_rows_layout.setSpacing(4)
        self.pico_bind_scroll.setWidget(self.pico_bind_wrap)
        bind_layout.addWidget(self.pico_bind_scroll, 1)
        input_layout.addWidget(bind_box)
        bind_box.setVisible(False)
        body_layout.addWidget(input_box)

        fw_box = QGroupBox("Config Upload")
        fw_layout = QVBoxLayout(fw_box)
        fw_row = QHBoxLayout()
        self.pico_fw_json_path = QLineEdit()
        self.pico_fw_json_path.setPlaceholderText("Select a Pico config JSON file...")
        fw_row.addWidget(self.pico_fw_json_path, 1)
        self.pico_fw_browse_btn = QPushButton("Browse")
        self.pico_fw_browse_btn.clicked.connect(self._browse_pico_firmware_json)
        fw_row.addWidget(self.pico_fw_browse_btn)
        self.pico_fw_show_btn = QPushButton("Show Config")
        self.pico_fw_show_btn.clicked.connect(self._show_pico_firmware_json)
        fw_row.addWidget(self.pico_fw_show_btn)
        self.pico_read_device_json_btn = QPushButton("Read Device JSON")
        self.pico_read_device_json_btn.clicked.connect(self._read_pico_device_json)
        fw_row.addWidget(self.pico_read_device_json_btn)
        self.pico_flash_btn = QPushButton("Send Config")
        self.pico_flash_btn.clicked.connect(self._flash_pico_firmware_json)
        fw_row.addWidget(self.pico_flash_btn)
        self.pico_clear_log_btn = QPushButton("Clear Log")
        self.pico_clear_log_btn.clicked.connect(self._clear_pico_logs)
        fw_row.addWidget(self.pico_clear_log_btn)
        fw_layout.addLayout(fw_row)
        self.pico_fw_json_path.textChanged.connect(self._update_pico_loaded_json_title)

        self.pico_loaded_json_title = QLabel("Loaded JSON: (none)")
        self.pico_loaded_json_title.setStyleSheet("color: #7dd3fc; font-weight: 700;")
        fw_layout.addWidget(self.pico_loaded_json_title)

        self.pico_log = QTextEdit()
        self.pico_log.setReadOnly(True)
        self.pico_log.setMinimumHeight(120)
        fw_layout.addWidget(self.pico_log, 1)
        pico_log_copy_row = QHBoxLayout()
        pico_log_copy_row.addWidget(self._make_copy_button(lambda: self.pico_log.toPlainText(), "Pico log"))
        pico_log_copy_row.addStretch(1)
        fw_layout.addLayout(pico_log_copy_row)
        body_layout.addWidget(fw_box)

        uf2_box = QGroupBox("Firmware (UF2)")
        uf2_layout = QVBoxLayout(uf2_box)
        uf2_row = QHBoxLayout()
        self.pico_uf2_path = QLineEdit()
        self.pico_uf2_path.setPlaceholderText("Select a Pico UF2 firmware file...")
        with contextlib.suppress(Exception):
            guessed = self._guess_latest_pico_uf2()
            if guessed:
                self.pico_uf2_path.setText(guessed)
        uf2_row.addWidget(self.pico_uf2_path, 1)
        self.pico_uf2_browse_btn = QPushButton("Browse UF2")
        self.pico_uf2_browse_btn.clicked.connect(self._browse_pico_uf2_firmware)
        uf2_row.addWidget(self.pico_uf2_browse_btn)
        uf2_layout.addLayout(uf2_row)

        bootsel_row = QHBoxLayout()
        self.pico_bootsel_path = QLineEdit()
        self.pico_bootsel_path.setPlaceholderText("BOOTSEL drive (auto-detects RPI-RP2)")
        bootsel_row.addWidget(self.pico_bootsel_path, 1)
        self.pico_bootsel_detect_btn = QPushButton("Detect BOOTSEL")
        self.pico_bootsel_detect_btn.clicked.connect(self._detect_pico_bootsel_drive)
        bootsel_row.addWidget(self.pico_bootsel_detect_btn)
        self.pico_bootsel_browse_btn = QPushButton("Browse Drive")
        self.pico_bootsel_browse_btn.clicked.connect(self._browse_pico_bootsel_drive)
        bootsel_row.addWidget(self.pico_bootsel_browse_btn)
        uf2_layout.addLayout(bootsel_row)

        uf2_actions = QHBoxLayout()
        self.pico_fwinfo_btn = QPushButton("Read Firmware Info")
        self.pico_fwinfo_btn.clicked.connect(self._read_pico_firmware_info)
        uf2_actions.addWidget(self.pico_fwinfo_btn)
        self.pico_flash_uf2_btn = QPushButton("Flash UF2")
        self.pico_flash_uf2_btn.clicked.connect(self._flash_pico_uf2)
        uf2_actions.addWidget(self.pico_flash_uf2_btn)
        uf2_actions.addStretch(1)
        uf2_layout.addLayout(uf2_actions)

        uf2_note = QLabel(
            "Flash note: hold BOOTSEL while plugging in the Pico, then copy the UF2 to the RPI-RP2 drive."
        )
        uf2_note.setWordWrap(True)
        uf2_note.setStyleSheet("color:#9aa4b2;")
        uf2_layout.addWidget(uf2_note)
        body_layout.addWidget(uf2_box)

        note = QLabel(
            "Supports multiple Pico devices. Select one from the dropdown after Detect.\n"
            "Command templates accept {port} and {value}; use \\n for newline."
        )
        note.setWordWrap(True)
        body_layout.addWidget(note)
        body_layout.addStretch(1)

    def _build_pinscape_ui(self):
        layout = self._create_tab_layout(
            self.pinscape_tab,
            "Pinscape KL25Z",
            "Detect legacy Pinscape controllers on the FRDM-KL25Z and test output ports.",
            "pinscape",
            ["pinscape-kl25z.jpg", "pinscape.jpg", "kl25z.jpg", "kl25z.png"],
        )

        body_scroll = QScrollArea()
        body_scroll.setWidgetResizable(True)
        layout.addWidget(body_scroll, 1)
        body = QWidget()
        body_scroll.setWidget(body)
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(10)

        detect_box = QGroupBox("Pinscape USB Detection")
        detect_layout = QVBoxLayout(detect_box)
        detect_row = QHBoxLayout()
        self.pinscape_detect_btn = QPushButton("Detect Pinscape USB")
        self.pinscape_detect_btn.clicked.connect(self._detect_pinscape_devices)
        self.pinscape_read_info_btn = QPushButton("Read Pinscape Info")
        self.pinscape_read_info_btn.clicked.connect(self._read_pinscape_info)
        self.pinscape_udev_btn = QPushButton("Create Udev Rule")
        self.pinscape_udev_btn.clicked.connect(self._create_pinscape_udev_rule)
        self.pinscape_detect_status = QLabel("Not Detected")
        self._set_detect_status(self.pinscape_detect_status, "Not Detected", False)
        detect_row.addWidget(self.pinscape_detect_btn)
        detect_row.addWidget(self.pinscape_read_info_btn)
        detect_row.addWidget(self.pinscape_udev_btn)
        detect_row.addWidget(self.pinscape_detect_status)
        detect_row.addStretch(1)
        detect_layout.addLayout(detect_row)

        self.pinscape_device_combo = QComboBox()
        self.pinscape_device_combo.setMinimumContentsLength(48)
        detect_layout.addWidget(self.pinscape_device_combo)
        self.pinscape_config_summary = QLabel("Config: (none loaded)")
        self.pinscape_config_summary.setStyleSheet("color:#9aa4b2;")
        self.pinscape_config_summary.setWordWrap(True)
        detect_layout.addWidget(self.pinscape_config_summary)
        self.pinscape_info = QTextEdit()
        self.pinscape_info.setReadOnly(True)
        self.pinscape_info.setMinimumHeight(110)
        self.pinscape_info.setMaximumHeight(150)
        self.pinscape_info.setPlainText("Pinscape info: click Detect Pinscape USB, then Read Pinscape Info.")
        detect_layout.addWidget(self.pinscape_info)
        body_layout.addWidget(detect_box)

        test_box = QGroupBox("Output Test")
        test_layout = QVBoxLayout(test_box)

        controls_row = QHBoxLayout()
        controls_row.addWidget(QLabel("Pulse (ms)"))
        self.pinscape_pulse_ms = QSpinBox()
        self.pinscape_pulse_ms.setRange(20, 5000)
        self.pinscape_pulse_ms.setValue(250)
        controls_row.addWidget(self.pinscape_pulse_ms)
        self.pinscape_save_config_btn = QPushButton("Save Pinscape Config")
        self.pinscape_save_config_btn.clicked.connect(self._save_pinscape_mapping_config)
        controls_row.addWidget(self.pinscape_save_config_btn)
        self.pinscape_load_config_btn = QPushButton("Load Pinscape Config")
        self.pinscape_load_config_btn.clicked.connect(self._load_pinscape_mapping_config)
        controls_row.addWidget(self.pinscape_load_config_btn)
        self.pinscape_flash_config_btn = QPushButton("Flash Config")
        self.pinscape_flash_config_btn.clicked.connect(self._flash_pinscape_config_to_kl25z)
        controls_row.addWidget(self.pinscape_flash_config_btn)
        self.pinscape_flash_fw_btn = QPushButton("Flash Firmware")
        self.pinscape_flash_fw_btn.clicked.connect(self._flash_pinscape_firmware_prompt)
        controls_row.addWidget(self.pinscape_flash_fw_btn)
        controls_row.addStretch(1)
        test_layout.addLayout(controls_row)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.pinscape_ports_wrap = QWidget()
        self.pinscape_ports_layout = QVBoxLayout(self.pinscape_ports_wrap)
        self.pinscape_ports_layout.setContentsMargins(0, 0, 0, 0)
        self.pinscape_ports_layout.setSpacing(4)
        scroll.setWidget(self.pinscape_ports_wrap)
        scroll.setMinimumHeight(320)
        test_layout.addWidget(scroll, 1)
        self._refresh_pinscape_port_buttons()

        input_box = QGroupBox("Input Tester")
        input_layout = QVBoxLayout(input_box)
        input_row = QHBoxLayout()
        self.pinscape_input_start_btn = QPushButton("Start Input Test")
        self.pinscape_input_start_btn.clicked.connect(self._toggle_pinscape_input_test)
        input_row.addWidget(self.pinscape_input_start_btn)
        self.pinscape_bind_btn = QPushButton("Bind Buttons")
        self.pinscape_bind_btn.clicked.connect(self._start_pinscape_button_binding_walkthrough)
        input_row.addWidget(self.pinscape_bind_btn)
        self.pinscape_input_status = QLabel("Not running")
        input_row.addWidget(self.pinscape_input_status)
        input_row.addWidget(QLabel("Plunger Axis"))
        self.pinscape_plunger_axis_combo = QComboBox()
        input_row.addWidget(self.pinscape_plunger_axis_combo)
        input_row.addStretch(1)
        input_layout.addLayout(input_row)
        self.pinscape_bind_status = QLabel("Binding: off")
        self.pinscape_bind_status.setStyleSheet("color:#9aa4b2;")
        self.pinscape_bind_status.setWordWrap(True)
        input_layout.addWidget(self.pinscape_bind_status)

        plunger_row = QHBoxLayout()
        plunger_row.addWidget(QLabel("Plunger Pull"))
        self.pinscape_plunger_bar = QProgressBar()
        self.pinscape_plunger_bar.setRange(0, 100)
        self.pinscape_plunger_bar.setValue(0)
        self.pinscape_plunger_bar.setFormat("%p%")
        self.pinscape_plunger_bar.setMinimumHeight(18)
        plunger_row.addWidget(self.pinscape_plunger_bar, 1)
        self.pinscape_plunger_value = QLabel("0%")
        plunger_row.addWidget(self.pinscape_plunger_value)
        input_layout.addLayout(plunger_row)

        self.pinscape_axis_status = QLabel("Axes: (not running)")
        self.pinscape_axis_status.setStyleSheet("color:#9aa4b2;")
        self.pinscape_axis_status.setWordWrap(True)
        input_layout.addWidget(self.pinscape_axis_status)

        self.pinscape_buttons_scroll = QScrollArea()
        self.pinscape_buttons_scroll.setWidgetResizable(True)
        self.pinscape_buttons_scroll.setMinimumHeight(360)
        self.pinscape_buttons_wrap = QWidget()
        self.pinscape_buttons_layout = QVBoxLayout(self.pinscape_buttons_wrap)
        self.pinscape_buttons_layout.setContentsMargins(0, 0, 0, 0)
        self.pinscape_buttons_layout.setSpacing(4)
        self.pinscape_buttons_scroll.setWidget(self.pinscape_buttons_wrap)
        input_layout.addWidget(self.pinscape_buttons_scroll, 1)

        top_row = QHBoxLayout()
        top_row.addWidget(test_box, 1)
        top_row.addWidget(input_box, 1)
        body_layout.addLayout(top_row)

        assign_row = QHBoxLayout()
        output_assign_box = QGroupBox("Output Assignments")
        output_assign_layout = QVBoxLayout(output_assign_box)
        self.pinscape_output_legend = QTextEdit()
        self.pinscape_output_legend.setReadOnly(True)
        self.pinscape_output_legend.setMinimumHeight(280)
        output_assign_layout.addWidget(self.pinscape_output_legend, 1)
        assign_row.addWidget(output_assign_box, 1)

        input_assign_box = QGroupBox("Input Assignments")
        input_assign_layout = QVBoxLayout(input_assign_box)
        self.pinscape_input_legend = QTextEdit()
        self.pinscape_input_legend.setReadOnly(True)
        self.pinscape_input_legend.setMinimumHeight(280)
        input_assign_layout.addWidget(self.pinscape_input_legend, 1)
        assign_row.addWidget(input_assign_box, 1)
        body_layout.addLayout(assign_row)

        note = QLabel(
            "This tab uses the legacy Pinscape KL25Z HID extended output protocol. "
            "Default testing is 32 ports, but you can raise the port count if your firmware is configured with more outputs.\n"
            "KL25Z button/plunger testing reads the Linux joystick interface exposed by Pinscape."
        )
        note.setWordWrap(True)
        body_layout.addWidget(note)
        body_layout.addStretch(1)
        self.pinscape_device_combo.currentIndexChanged.connect(self._refresh_pinscape_input_preview_from_selected_device)
        self.pinscape_js_buttons = 24
        self.pinscape_js_button_values = [0] * self.pinscape_js_buttons
        self.pinscape_binding_active = False
        self.pinscape_binding_index = 0
        self.pinscape_binding_roles = []
        self._build_pinscape_button_rows()

    def _build_arnoz_ui(self):
        layout = self._create_tab_layout(
            self.arnoz_tab,
            "Arnoz Boards",
            "Detect Arnoz controllers and test board output ports.",
            "arnoz",
            ["arnoz.jpg", "arnoz.png", "ledwiz.jpg", "configuration.png"],
            image_fit_mode="contain",
        )

        detect_box = QGroupBox("Arnoz USB Detection")
        detect_layout = QVBoxLayout(detect_box)
        detect_row = QHBoxLayout()
        self.arnoz_detect_btn = QPushButton("Detect Arnoz USB")
        self.arnoz_detect_btn.clicked.connect(self._detect_arnoz_devices)
        self.arnoz_udev_btn = QPushButton("Create Udev Rule")
        self.arnoz_udev_btn.clicked.connect(self._create_arnoz_udev_rule)
        self.arnoz_detect_status = QLabel("Not Detected")
        self._set_detect_status(self.arnoz_detect_status, "Not Detected", False)
        detect_row.addWidget(self.arnoz_detect_btn)
        detect_row.addWidget(self.arnoz_udev_btn)
        detect_row.addWidget(self.arnoz_detect_status)
        detect_row.addStretch(1)
        detect_layout.addLayout(detect_row)

        self.arnoz_device_combo = QComboBox()
        self.arnoz_device_combo.setMinimumContentsLength(48)
        detect_layout.addWidget(self.arnoz_device_combo)

        transport_row = QHBoxLayout()
        transport_row.addWidget(QLabel("Transport"))
        self.arnoz_transport_combo = QComboBox()
        self.arnoz_transport_combo.addItem("HID", "hid")
        self.arnoz_transport_combo.addItem("Serial (/dev/cu.*)", "serial")
        if sys.platform == "darwin":
            # DudesCab testing on macOS now prioritizes strict HID interface routing.
            self.arnoz_transport_combo.setCurrentIndex(0)
        transport_row.addWidget(self.arnoz_transport_combo)
        transport_row.addWidget(QLabel("Baud"))
        self.arnoz_serial_baud = QSpinBox()
        self.arnoz_serial_baud.setRange(1200, 4000000)
        self.arnoz_serial_baud.setValue(115200)
        transport_row.addWidget(self.arnoz_serial_baud)
        transport_row.addStretch(1)
        detect_layout.addLayout(transport_row)

        self.arnoz_info = QTextEdit()
        self.arnoz_info.setReadOnly(True)
        self.arnoz_info.setMinimumHeight(120)
        detect_layout.addWidget(self.arnoz_info, 1)
        arnoz_copy_row = QHBoxLayout()
        arnoz_copy_row.addWidget(self._make_copy_button(lambda: self.arnoz_info.toPlainText(), "Arnoz info"))
        arnoz_copy_row.addStretch(1)
        detect_layout.addLayout(arnoz_copy_row)
        layout.addWidget(detect_box)

        test_box = QGroupBox("Board Port Test")
        test_layout = QVBoxLayout(test_box)

        board_row = QHBoxLayout()
        board_row.addWidget(QLabel("Board"))
        self.arnoz_board_combo = QComboBox()
        self.arnoz_board_combo.addItem("MOS'LIGHT (5 RGB + Strobe, 16 ports)", "moslight16")
        self.arnoz_board_combo.addItem("Walter Driver v1 (16 PWM ports)", "walter16")
        self.arnoz_board_combo.addItem("MOS8 (8 outputs)", "mos8")
        self.arnoz_board_combo.addItem("MOS4 (4 outputs)", "mos4")
        self.arnoz_board_combo.addItem("MiniMOS4 (4 outputs)", "minimos4")
        self.arnoz_board_combo.addItem("Dude's Cab + 1 Walter (16 outputs)", "dudecab16")
        self.arnoz_board_combo.currentIndexChanged.connect(self._refresh_arnoz_port_buttons)
        board_row.addWidget(self.arnoz_board_combo, 1)
        board_row.addStretch(1)
        test_layout.addLayout(board_row)

        pulse_row = QHBoxLayout()
        pulse_row.addWidget(QLabel("Pulse (ms)"))
        self.arnoz_pulse_ms = QSpinBox()
        self.arnoz_pulse_ms.setRange(20, 5000)
        self.arnoz_pulse_ms.setValue(300)
        pulse_row.addWidget(self.arnoz_pulse_ms)
        pulse_row.addWidget(QLabel("First DOF Output"))
        self.arnoz_first_output = QSpinBox()
        self.arnoz_first_output.setRange(1, 128)
        self.arnoz_first_output.setValue(1)
        self.arnoz_first_output.valueChanged.connect(self._refresh_arnoz_port_buttons)
        pulse_row.addWidget(self.arnoz_first_output)
        pulse_row.addStretch(1)
        test_layout.addLayout(pulse_row)

        self.arnoz_ports_wrap = QWidget()
        self.arnoz_ports_layout = QVBoxLayout(self.arnoz_ports_wrap)
        self.arnoz_ports_layout.setContentsMargins(0, 0, 0, 0)
        self.arnoz_ports_layout.setSpacing(6)
        test_layout.addWidget(self.arnoz_ports_wrap, 1)
        layout.addWidget(test_box, 1)

        self.arnoz_note = QLabel("")
        self.arnoz_note.setWordWrap(True)
        self.arnoz_note.setStyleSheet("color: #9aa4b2;")
        layout.addWidget(self.arnoz_note)
        layout.addStretch(1)

        self._refresh_arnoz_port_buttons()

    def _arnoz_board_profiles(self):
        moslight_ports = []
        for led_index in range(1, 6):
            base = (led_index - 1) * 3
            moslight_ports.extend(
                [
                    (base + 1, f"LED{led_index} R"),
                    (base + 2, f"LED{led_index} G"),
                    (base + 3, f"LED{led_index} B"),
                ]
            )
        moslight_ports.append((16, "Strobe"))
        return {
            "moslight16": {
                "note": (
                    "MOS'LIGHT official map: LED1=ports 1-2-3, LED2=4-5-6, LED3=7-8-9, "
                    "LED4=10-11-12, LED5=13-14-15, STROBE=16. "
                    "Ports are low-side outputs (toy negative switching)."
                ),
                "ports": moslight_ports,
                "max_port": 16,
            },
            "walter16": {
                "note": "Walter Driver v1: 16 PWM outputs. Assign names per your cab wiring.",
                "ports": [(n, f"WALTER OUT{n:02d}") for n in range(1, 17)],
                "max_port": 16,
            },
            "mos8": {
                "note": "MOS8 daughter card profile: 8 high-power toy outputs.",
                "ports": [(n, f"MOS8 OUT{n}") for n in range(1, 9)],
                "max_port": 8,
            },
            "mos4": {
                "note": "MOS4 daughter card profile: 4 high-power toy outputs.",
                "ports": [(n, f"MOS4 OUT{n}") for n in range(1, 5)],
                "max_port": 4,
            },
            "minimos4": {
                "note": "MiniMOS4 daughter card profile: 4 low-current toy outputs.",
                "ports": [(n, f"MiniMOS4 OUT{n}") for n in range(1, 5)],
                "max_port": 4,
            },
            "dudecab16": {
                "note": (
                    "Dude's Cab uses Walter extensions for classic toy outputs. "
                    "This profile tests one 16-output extension block."
                ),
                "ports": [(n, f"DUDE/WALTER OUT{n:02d}") for n in range(1, 17)],
                "max_port": 16,
            },
        }

    def _refresh_arnoz_port_buttons(self):
        if not hasattr(self, "arnoz_ports_layout"):
            return
        while self.arnoz_ports_layout.count():
            item = self.arnoz_ports_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        board_key = self.arnoz_board_combo.currentData() if hasattr(self, "arnoz_board_combo") else "moslight16"
        profile = self._arnoz_board_profiles().get(board_key) or self._arnoz_board_profiles()["moslight16"]
        first_output = int(self.arnoz_first_output.value()) if hasattr(self, "arnoz_first_output") else 1

        row = QHBoxLayout()
        row.setSpacing(4)
        count_in_row = 0
        for local_port, label in profile["ports"]:
            global_port = self._arnoz_global_port(local_port)
            btn = QPushButton(f"{label} ({global_port})")
            btn.setToolTip(
                f"Pulse {label} on DOF output {global_port} "
                f"(local {local_port}, first={first_output})"
            )
            btn.clicked.connect(
                lambda _checked=False, lp=local_port, title=label: self._on_arnoz_port_button_clicked(lp, title)
            )
            row.addWidget(btn)
            count_in_row += 1
            if count_in_row >= 3:
                row.addStretch(1)
                self.arnoz_ports_layout.addLayout(row)
                row = QHBoxLayout()
                row.setSpacing(4)
                count_in_row = 0
        if count_in_row > 0:
            row.addStretch(1)
            self.arnoz_ports_layout.addLayout(row)
        self.arnoz_ports_layout.addStretch(1)
        end_output = self._arnoz_global_port(int(profile.get("max_port", 16)))
        self.arnoz_note.setText(
            profile.get("note", "")
            + f"\nCurrent mapping: local ports 1-{int(profile.get('max_port', 16))} -> DOF outputs "
            + f"{first_output}-{end_output}."
            + "\nIf no LEDs trigger, verify Walter output enable/address in Dude's Cab Configurator."
        )

    def _on_arnoz_port_button_clicked(self, local_port: int, label: str):
        try:
            self._test_arnoz_output_port(local_port, label)
        except Exception as e:
            self.log_queue.put(f"Arnoz UI handler exception: {e}")

    def _arnoz_global_port(self, local_port: int):
        first_output = int(self.arnoz_first_output.value()) if hasattr(self, "arnoz_first_output") else 1
        return max(1, min(128, first_output + int(local_port) - 1))

    def _looks_like_arnoz_usb_device(self, dev):
        name = (dev.get("name", "") or "").lower()
        manufacturer = (dev.get("manufacturer", "") or "").lower()
        path = (dev.get("path", "") or "").lower()
        vendor = self._normalize_usb_id_token(dev.get("vendor", ""))
        product = self._normalize_usb_id_token(dev.get("product", ""))
        haystack = f"{name} {manufacturer} {path}"
        # Explicit Arnoz family names always win.
        if any(
            token in haystack
            for token in (
                "arnoz",
                "dudecab",
                "dude's cab",
                "dude cab",
                "dude",
                "walter",
                "moslight",
                "mos-light",
                "mos8",
                "mos4",
                "minimos4",
            )
        ):
            return True
        # Exclude explicit Pico/Pinscape text matches from Arnoz tab.
        if any(token in haystack for token in ("pinscape", "pico", "rp2040", "raspberry pi")):
            return False
        # Some Dude/Walter interfaces expose generic LEDWiz-compatible HID names.
        if self._looks_like_ledwiz_usb_device(dev):
            return True
        # Avoid auto-matching unrelated unknown USB devices.
        if vendor == "0x1209" and product == "0xeaeb":
            return False
        return False

    def _collect_arnoz_usb_devices(self):
        devices = self._collect_usb_devices_by_tokens()
        return [dev for dev in devices if self._looks_like_arnoz_usb_device(dev)]

    def _arnoz_device_label(self, dev):
        name = dev.get("name", "Unknown")
        vendor = self._normalize_usb_id_token(dev.get("vendor", "")) or "unknown"
        product = self._normalize_usb_id_token(dev.get("product", "")) or "unknown"
        serial = (dev.get("serial", "") or "").strip() or "Unknown"
        iface = dev.get("interface_number", None)
        if iface is None:
            return f"{name} [{vendor}:{product}] SN={serial}"
        return f"{name} [{vendor}:{product}] IF={iface} SN={serial}"

    def _is_hid_style_device(self, dev):
        path = (dev.get("path", "") or "").strip().lower()
        return path.startswith("hid/")

    def _device_interface_number(self, dev):
        if not dev:
            return -1
        try:
            raw = dev.get("interface_number", -1)
            if raw is None:
                return -1
            return int(raw)
        except Exception:
            return -1

    def _is_dudescab_device(self, dev):
        if not dev:
            return False
        vid = self._usb_id_to_int(dev.get("vendor", ""), 0)
        pid = self._usb_id_to_int(dev.get("product", ""), 0)
        # Keep this strictly VID/PID based so generic row labels from different
        # macOS enumerators still route through the proven DudesCab path.
        return (vid, pid) == (0x2E8A, 0x106F)

    def _infer_arnoz_usb_role(self, dev):
        name = (dev.get("name", "") or "").lower()
        manufacturer = (dev.get("manufacturer", "") or "").lower()
        path = (dev.get("path", "") or "").lower()
        haystack = f"{name} {manufacturer} {path}"
        if "dude" in haystack or "dudecab" in haystack:
            return "Dude's Cab main controller (USB host)"
        if "walter" in haystack:
            return "Walter Driver controller (USB host)"
        if "moslight" in haystack or "mos-light" in haystack:
            return "MOS'LIGHT board (direct USB)"
        return "LEDWiz-compatible host controller (Dude's Cab/Walter style)"

    def _detect_arnoz_devices(self):
        devices = self._collect_arnoz_usb_devices()
        hid_devices = self._collect_hid_devices_macos()
        hid_arnoz = [dev for dev in hid_devices if self._looks_like_arnoz_usb_device(dev)]
        port_details = self._collect_serial_port_details()
        self.arnoz_cmd_remap_runtime = {}
        self.arnoz_serial_rx_buffer = bytearray()
        if hid_arnoz:
            devices.extend(hid_arnoz)

        deduped = []
        seen_index = {}
        for dev in devices:
            vendor = self._normalize_usb_id_token(dev.get("vendor", ""))
            product = self._normalize_usb_id_token(dev.get("product", ""))
            serial = self._serial_norm(dev.get("serial", ""))
            location = (dev.get("location_id", "") or "").strip().lower()
            if not location or location == "unknown":
                location = (dev.get("path", "") or "").strip().lower()
            # Prefer one logical device row per physical board.
            # If serial exists, use it as the main dedup key and collapse
            # USB-tree + HID views into one row (HID preferred).
            if serial and serial != "unknown":
                key = (vendor, product, serial)
            else:
                key = (vendor, product, serial, location)
            idx = seen_index.get(key)
            if idx is None:
                seen_index[key] = len(deduped)
                deduped.append(dev)
                continue
            keep = deduped[idx]
            if self._is_hid_style_device(dev) and not self._is_hid_style_device(keep):
                deduped[idx] = dev

        # Put HID devices first so default selection is test-ready on macOS.
        deduped.sort(key=lambda d: 0 if self._is_hid_style_device(d) else 1)
        for dev in deduped:
            dev["serial_port"] = self._match_serial_port_for_device(dev, port_details)

        self.arnoz_detected_devices = deduped
        self.arnoz_device_combo.clear()
        if not deduped:
            self._set_detect_status(self.arnoz_detect_status, "Not Detected", False)
            self.arnoz_info.setPlainText(
                "No Arnoz/LEDWiz-compatible USB devices found.\n"
                "Connect the board and click Detect again."
            )
            self.log_queue.put("Arnoz detect: no matching USB/HID device found.")
            return

        lines = [
            "Topology note:",
            "- USB detection can identify the main host controller (Dude's Cab/Walter).",
            "- Walter daughter cards (MOS'LIGHT/MOS8/MOS4) are usually not independently USB-visible.",
            "- Select the board profile in the dropdown to test downstream port maps.",
            "",
        ]
        for idx, dev in enumerate(deduped, 1):
            self.arnoz_device_combo.addItem(self._arnoz_device_label(dev), dev)
            lines.append(
                f"[{idx}] {self._arnoz_device_label(dev)}\n"
                f"  Role: {self._infer_arnoz_usb_role(dev)}\n"
                f"  Path: {dev.get('path', 'Unknown')}\n"
                f"  Location: {dev.get('location_id', 'Unknown')}\n"
                f"  Serial Port: {dev.get('serial_port', '') or '(none)'}"
            )
        self._set_detect_status(self.arnoz_detect_status, f"Detected: {len(deduped)} device(s)", True)
        self.arnoz_info.setPlainText("\n\n".join(lines))
        self.log_queue.put(f"Arnoz detect: found {len(deduped)} matching USB device(s).")

    def _get_selected_arnoz_device(self, prefer_hid: bool = True):
        selected = self.arnoz_device_combo.currentData() if hasattr(self, "arnoz_device_combo") else None
        mode = self._arnoz_transport_mode()
        if (
            prefer_hid
            and mode == "hid"
            and selected
            and self._is_hid_style_device(selected)
            and self._is_dudescab_device(selected)
            and self._device_interface_number(selected) != 3
        ):
            for dev in self.arnoz_detected_devices:
                if (
                    self._is_hid_style_device(dev)
                    and self._is_dudescab_device(dev)
                    and self._device_interface_number(dev) == 3
                ):
                    if hasattr(self, "arnoz_device_combo"):
                        idx = self.arnoz_device_combo.findData(dev)
                        if idx >= 0:
                            self.arnoz_device_combo.setCurrentIndex(idx)
                    selected = dev
                    break
        if selected and (not prefer_hid or self._is_hid_style_device(selected)):
            return selected
        # If current selection is not HID-ready, automatically pick first HID entry.
        if prefer_hid:
            # Proven macOS DudesCab output path is HID interface 3.
            for dev in self.arnoz_detected_devices:
                if not self._is_hid_style_device(dev):
                    continue
                if self._is_dudescab_device(dev) and self._device_interface_number(dev) == 3:
                    if hasattr(self, "arnoz_device_combo"):
                        idx = self.arnoz_device_combo.findData(dev)
                        if idx >= 0:
                            self.arnoz_device_combo.setCurrentIndex(idx)
                    return dev
            for dev in self.arnoz_detected_devices:
                if self._is_hid_style_device(dev):
                    if hasattr(self, "arnoz_device_combo"):
                        idx = self.arnoz_device_combo.findData(dev)
                        if idx >= 0:
                            self.arnoz_device_combo.setCurrentIndex(idx)
                    return dev
        if selected:
            return selected
        if self.arnoz_detected_devices:
            return self.arnoz_detected_devices[0]
        return None

    def _arnoz_transport_mode(self):
        if hasattr(self, "arnoz_transport_combo"):
            mode = (self.arnoz_transport_combo.currentData() or "").strip().lower()
            if mode in ("hid", "serial"):
                return mode
        return "hid"

    def _autofill_arnoz_manual_port(self):
        chosen = ""
        selected = self._get_selected_arnoz_device(prefer_hid=False)
        if selected:
            chosen = (selected.get("serial_port", "") or "").strip()
        if not chosen:
            ports = serial_ports()
            for p in ports:
                low = p.lower()
                if "usbmodem" in low or "usbserial" in low:
                    chosen = p
                    break
            if not chosen and ports:
                chosen = ports[0]
        if not chosen:
            QMessageBox.information(self, "Arnoz Serial", "No serial ports found.")
            return
        self.arnoz_manual_port.setText(chosen)
        self.log_queue.put(f"Arnoz serial candidate selected: {chosen}")

    def _open_selected_arnoz_serial(self, selected_device=None):
        if serial is None:
            raise RuntimeError("pyserial is missing in this runtime.")
        port = ""
        selected = selected_device or self._get_selected_arnoz_device(prefer_hid=False)
        if not port and selected:
            port = (selected.get("serial_port", "") or "").strip()
        if not port:
            ports = serial_ports()
            if not ports:
                raise RuntimeError("No serial ports detected.")
            for p in ports:
                low = p.lower()
                if "usbmodem" in low or "usbserial" in low:
                    port = p
                    break
            if not port:
                port = ports[0]
        baud = int(self.arnoz_serial_baud.value()) if hasattr(self, "arnoz_serial_baud") else 115200
        # Small read timeout lets us capture response frames without stalling UI.
        return serial.Serial(port=port, baudrate=baud, timeout=0.03, write_timeout=0.1), port

    def _arnoz_known_commands(self):
        return {1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 100, 101, 102, 103, 104, 105, 106, 107, 110, 113, 114, 115, 116, 117}

    def _arnoz_try_parse_runtime_remap(self, payload: bytes):
        # Best-effort parser for GetConfig-like payloads; only apply strong matches.
        p = bytes(payload or b"")
        if len(p) < 8:
            return
        known = self._arnoz_known_commands()
        scores = {}
        # Pattern A: [cmd, remap]
        for i in range(0, len(p) - 1):
            c = int(p[i])
            r = int(p[i + 1])
            if c in known and r in known and c != r:
                scores[(c, r)] = scores.get((c, r), 0) + 1
        # Pattern B: [cmd, 0, 0, remap]
        for i in range(0, len(p) - 3):
            c = int(p[i])
            r = int(p[i + 3])
            if c in known and r in known and c != r and p[i + 1] == 0 and p[i + 2] == 0:
                scores[(c, r)] = scores.get((c, r), 0) + 2
        if not scores:
            return
        remap = dict(self.arnoz_cmd_remap_runtime or {})
        changed = False
        for (cmd, mapped), score in sorted(scores.items(), key=lambda kv: kv[1], reverse=True):
            if score < 2:
                continue
            if remap.get(cmd) != mapped:
                remap[cmd] = mapped
                changed = True
        if changed:
            self.arnoz_cmd_remap_runtime = remap
            ordered = ", ".join(f"{k}->{v}" for k, v in sorted(remap.items()))
            self.log_queue.put(f"Arnoz remap table (runtime): {ordered}")

    def _arnoz_parse_serial_rx_frames(self, data: bytes):
        if not data:
            return
        self.arnoz_serial_rx_buffer.extend(data)
        # Keep buffer bounded if framing gets desynced.
        if len(self.arnoz_serial_rx_buffer) > 8192:
            self.arnoz_serial_rx_buffer = self.arnoz_serial_rx_buffer[-4096:]
        while len(self.arnoz_serial_rx_buffer) >= 5:
            rid = int(self.arnoz_serial_rx_buffer[0])
            cmd = int(self.arnoz_serial_rx_buffer[1])
            part_idx = int(self.arnoz_serial_rx_buffer[2])
            part_count = int(self.arnoz_serial_rx_buffer[3])
            plen = int(self.arnoz_serial_rx_buffer[4])
            frame_len = 5 + plen
            if len(self.arnoz_serial_rx_buffer) < frame_len:
                break
            payload = bytes(self.arnoz_serial_rx_buffer[5:frame_len])
            del self.arnoz_serial_rx_buffer[:frame_len]
            self.log_queue.put(
                f"Arnoz SERIAL RX frame: rid={rid} cmd={cmd} part={part_idx}:{part_count} len={plen} payload={[int(b) for b in payload[:64]]}"
            )
            if cmd == 100:
                self._arnoz_try_parse_runtime_remap(payload)

    def _arnoz_drain_serial_rx(self, ser):
        if ser is None:
            return
        deadline = time.time() + 0.12
        while time.time() < deadline:
            try:
                waiting = int(getattr(ser, "in_waiting", 0) or 0)
                chunk = ser.read(min(waiting if waiting > 0 else 256, 256))
            except Exception:
                break
            if not chunk:
                if waiting <= 0:
                    break
                continue
            self.log_queue.put("Arnoz SERIAL RX: " + " ".join(f"{int(b):02X}" for b in bytes(chunk)))
            self._arnoz_parse_serial_rx_frames(bytes(chunk))

    def _test_arnoz_output_port(self, local_port: int, label: str = ""):
        p = self._arnoz_global_port(local_port)
        self._test_arnoz_global_output(p, label=label, local_port=local_port)

    def _test_arnoz_local_sequence(self, local_ports, reason: str = ""):
        pulse_ms = int(self.arnoz_pulse_ms.value()) if hasattr(self, "arnoz_pulse_ms") else 300
        mode = self._arnoz_transport_mode()
        selected = self._get_selected_arnoz_device(prefer_hid=(mode != "serial"))
        self.log_queue.put(
            f"Arnoz sequence test: locals={list(local_ports)} mode={mode.upper()} reason={reason or 'manual'} START"
        )
        if mode == "hid":
            if not selected or not self._is_hid_style_device(selected):
                self.log_queue.put("Arnoz sequence test blocked: HID mode requires selected HID endpoint.")
                QMessageBox.warning(
                    self,
                    "Arnoz Sequence Test",
                    "HID mode requires a selected HID endpoint.\nClick Detect and select a HID row, or use Serial.",
                )
                return
        try:
            for idx, local in enumerate(local_ports, 1):
                local = int(local)
                if local < 1 or local > 16:
                    continue
                global_port = self._arnoz_global_port(local)
                self.log_queue.put(
                    f"Arnoz sequence step {idx}/{len(local_ports)} ON: local={local} global={global_port}"
                )
                self._arnoz_send_cmd102_compat(local, 255, initialize=(idx == 1))
                QApplication.processEvents()
                time.sleep(max(0.04, pulse_ms / 1000.0))
                self.log_queue.put(
                    f"Arnoz sequence step {idx}/{len(local_ports)} OFF: local={local} global={global_port}"
                )
                self._arnoz_send_cmd102_compat(local, 0, initialize=False)
                QApplication.processEvents()
                time.sleep(0.08)
            self.log_queue.put("Arnoz sequence test: DONE")
        except Exception as e:
            self.log_queue.put(f"Arnoz sequence test failed: {e}")
            QMessageBox.warning(self, "Arnoz Sequence Test", f"Sequence failed.\n\n{e}")

    def _test_arnoz_global_output(self, p: int, label: str = "", local_port: int = None):
        pulse_ms = int(self.arnoz_pulse_ms.value()) if hasattr(self, "arnoz_pulse_ms") else 300
        mode = self._arnoz_transport_mode()
        selected = self._get_selected_arnoz_device(prefer_hid=(mode != "serial"))
        if mode == "hid":
            if not selected:
                QMessageBox.warning(self, "Arnoz Output Test", "No Arnoz board selected. Click Detect first.")
                return
            if not self._is_hid_style_device(selected):
                msg = (
                    "Selected Arnoz entry is not a HID endpoint.\n\n"
                    "On macOS, output test requires HID access from user mode.\n"
                    "Click Detect again and select the entry whose path starts with HID/, or switch to Serial fallback."
                )
                self.log_queue.put("Arnoz test blocked: selected device is not HID.")
                QMessageBox.warning(self, "Arnoz Output Test", msg)
                return
            if p > 32:
                msg = (
                    f"DOF output {p} is outside this tester's current HID write range (1-32).\n\n"
                    "Set 'First DOF Output' so the target ports fall into 1-32 for this test tool,\n"
                    "or use Dude's Cab Configurator / VPX DOF for full-range runtime tests."
                )
                self.log_queue.put(f"Arnoz test skipped: output {p} out of range for current tester.")
                QMessageBox.warning(self, "Arnoz Output Test", msg)
                return
        local = int(local_port) if local_port is not None else self._arnoz_global_to_local_port(p)
        try:
            self.log_queue.put(
                f"Arnoz test: pulsing {label or f'port {p}'} "
                + (f"(local={local_port}, global={p}) " if local_port is not None else f"(global={p}) ")
                + f"for {pulse_ms} ms via {mode.upper()} (1 pulse)"
            )
            for cycle in range(1, 2):
                if local is not None and 1 <= local <= 16:
                    self.log_queue.put(f"Arnoz pulse cycle {cycle}/1 ON (local={local})")
                    self._arnoz_send_cmd102_compat(local, 255, initialize=(cycle == 1))
                else:
                    mask = 1 << (p - 1)
                    self.log_queue.put(f"Arnoz pulse cycle {cycle}/1 ON (global={p})")
                    self._try_send_ledwiz_state_mask(mask, selected_device=selected, iokit_only=True)
                QApplication.processEvents()
                time.sleep(max(0.03, pulse_ms / 1000.0))
                if local is not None and 1 <= local <= 16:
                    self._arnoz_send_cmd102_compat(local, 0, initialize=False)
                else:
                    self._try_send_ledwiz_state_mask(0, selected_device=selected, iokit_only=True)
                QApplication.processEvents()
                time.sleep(0.08)
            self.log_queue.put(f"Arnoz test complete: port {p} off")
        except Exception as e:
            self.log_queue.put(f"Arnoz test FAIL on port {p}: {e}")
            QMessageBox.warning(self, "Arnoz Output Test", f"Failed to pulse output port {p}.\n\n{e}")

    def _pulse_arnoz_direct_output(self):
        p = int(self.arnoz_direct_output.value()) if hasattr(self, "arnoz_direct_output") else 1
        self._test_arnoz_global_output(p, label=f"DOF {p}")

    def _run_arnoz_diag_sequence_13_16(self):
        diag_path = Path("/Users/MF/Documents/Playground/Cab Maker/dudescab_diag.py")
        if not diag_path.exists():
            self.log_queue.put(f"Arnoz diag sequence missing script: {diag_path}")
            QMessageBox.warning(self, "Arnoz Diag Sequence", f"Missing script:\n\n{diag_path}")
            return
        py = self._pick_python_for_dudescab_diag()
        if not py:
            self.log_queue.put("Arnoz diag sequence: no python with hidapi+pyserial found.")
            QMessageBox.warning(
                self,
                "Arnoz Diag Sequence",
                "No Python interpreter with hidapi+pyserial was found.\n\n"
                "Install with:\npython3 -m pip install --user hidapi pyserial",
            )
            return
        pulse_ms = int(self.arnoz_pulse_ms.value()) if hasattr(self, "arnoz_pulse_ms") else 300
        b2_values = (16, 32, 64, 128)

        def task():
            self.log_queue.put(
                f"Arnoz diag sequence: START b2={list(b2_values)} pulse_ms={pulse_ms} iface=3 rid=3 py={py}"
            )
            for b2 in b2_values:
                cmd = [
                    py,
                    str(diag_path),
                    "--transport",
                    "hid",
                    "--iface",
                    "3",
                    "--rid",
                    "3",
                    "--b1",
                    "0",
                    "--b2",
                    str(b2),
                    "--pulse-ms",
                    str(pulse_ms),
                ]
                rc = self._run_cmd(cmd)
                if rc != 0:
                    self.log_queue.put(f"Arnoz diag sequence abort: b2={b2} failed rc={rc}")
                    return
            self.log_queue.put("Arnoz diag sequence: DONE")

        self._run_async(task)

    def _send_arnoz_cmd102(self, ext: int, b1: int, b2: int, value: int, initialize: bool = True):
        mode = self._arnoz_transport_mode()
        selected = self._get_selected_arnoz_device(prefer_hid=(mode != "serial"))
        detected_dude_hid = any(
            self._is_hid_style_device(d) and self._is_dudescab_device(d)
            for d in (self.arnoz_detected_devices or [])
        )
        is_dude_hid = mode == "hid" and (self._is_dudescab_device(selected) or detected_dude_hid)
        if is_dude_hid and (not selected or not self._is_hid_style_device(selected)):
            # Force a HID DudesCab endpoint even when combo selection points to a
            # non-HID dedup row.
            for dev in (self.arnoz_detected_devices or []):
                if self._is_hid_style_device(dev) and self._is_dudescab_device(dev):
                    selected = dev
                    break
        if mode == "hid":
            if not selected:
                raise RuntimeError("No Arnoz board selected. Click Detect first.")
            if not self._is_hid_style_device(selected):
                raise RuntimeError("Selected Arnoz entry is not a HID endpoint.")
        # Captured Windows traffic for Dude's Cab (VID:PID 2e8a:106f) shows direct
        # SendPwmOutputs frames on EP 0x03 with report-id 0x03, cmd 0x66 (102),
        # without extra init chatter per pulse.
        body = bytes([ext & 0xFF, b1 & 0xFF, b2 & 0xFF, value & 0xFF])
        last_err = None

        # For DudesCab HID, avoid init chatter and keep writes aligned with the
        # proven minimal path (single cmd 102 on RID 3).
        if initialize and not is_dude_hid:
            with contextlib.suppress(Exception):
                self._arnoz_initialize_session(selected_device=selected)

        if is_dude_hid:
            try:
                self._arnoz_send_command_payload(
                    102,
                    body,
                    selected_device=selected,
                    fallback_report_ids=(3,),
                    send_all_report_ids=False,
                )
                self.log_queue.put(f"Arnoz framed TX ok: cmds={[102]} payload={[int(b) for b in body]}")
                return
            except Exception as e:
                last_err = e
                self.log_queue.put(f"Arnoz framed TX miss: cmd=102 strict-path err={e}")

        # 1) Exact USB endpoint frame (from user USBPcap capture).
        if mode != "serial" and not is_dude_hid:
            try:
                if self._arnoz_send_usb_out_exact_cmd102(body, selected_device=selected):
                    self.log_queue.put(f"Arnoz exact TX ok: cmd=102 payload={[int(b) for b in body]}")
                    return
            except Exception as e:
                last_err = e
                self.log_queue.put(f"Arnoz exact TX miss: {e}")

        # 2) Framed command fallback.
        # DudesCab can remap command IDs at runtime; send PWM payload over
        # common observed IDs to survive remap differences.
        cmd_candidates = (102,) if is_dude_hid else (102, 5, 115)
        try:
            sent_any = False
            for cmd_id in cmd_candidates:
                try:
                    self._arnoz_send_command_payload(
                        cmd_id,
                        body,
                        selected_device=selected,
                        fallback_report_ids=((3,) if is_dude_hid else (3, 4, 5, 0)),
                        send_all_report_ids=(False if is_dude_hid else True),
                    )
                    sent_any = True
                except Exception as e:
                    last_err = e
                    self.log_queue.put(f"Arnoz framed TX miss: cmd={cmd_id} err={e}")
            if not sent_any:
                if last_err is not None:
                    raise last_err
                raise RuntimeError("Arnoz framed TX failed for all command candidates.")
            self.log_queue.put(
                f"Arnoz framed TX ok: cmds={list(cmd_candidates)} payload={[int(b) for b in body]}"
            )
            return
        except Exception as e:
            last_err = e
            self.log_queue.put(f"Arnoz framed TX miss: all cmd candidates err={e}")
        if last_err is not None:
            raise last_err

    def _arnoz_command_profiles(self):
        # Extracted from DudesCabHid.HidDeviceDesc static command table.
        return {
            1: 0,
            2: 0,
            3: 0,
            4: 0,
            5: 0,
            6: 0,
            7: 0,
            8: 0,
            9: 0,
            10: 0,
            100: 4,
            101: 4,
            102: 4,
            103: 4,
            104: 4,
            105: 4,
            106: 4,
            107: 4,
            110: 4,
            113: 3,
            114: 3,
            115: 3,
            116: 5,
            117: 5,
        }

    def _arnoz_report_id_candidates(self, command_id: int, fallback_report_ids=()):
        ids = []
        mapped = self._arnoz_command_profiles().get(int(command_id))
        if mapped is not None:
            ids.append(int(mapped))
        for rep in fallback_report_ids or ():
            if rep not in ids:
                ids.append(int(rep))
        if 0 not in ids:
            ids.append(0)
        return ids

    def _arnoz_effective_command_id(self, command_id: int):
        cmd = int(command_id)
        mapped = self.arnoz_cmd_remap_runtime.get(cmd)
        if mapped is None:
            return cmd
        return int(mapped)

    def _arnoz_send_command_payload(
        self,
        command_id: int,
        payload: bytes,
        selected_device=None,
        fallback_report_ids=(),
        send_all_report_ids: bool = False,
    ):
        if self._arnoz_transport_mode() == "serial":
            return self._arnoz_send_command_payload_serial(
                command_id,
                payload,
                selected_device=selected_device,
                fallback_report_ids=fallback_report_ids,
                send_all_report_ids=send_all_report_ids,
            )
        last_err = None
        effective_cmd = self._arnoz_effective_command_id(command_id)
        allow_usb_out = int(effective_cmd) == 102
        if (
            self._arnoz_transport_mode() == "hid"
            and self._is_dudescab_device(selected_device or self._get_selected_arnoz_device(prefer_hid=True))
        ):
            # macOS composite permissions block USB OUT for this board; strict
            # HID SetReport path is the proven route.
            allow_usb_out = False
        sent_any = False
        report_ids = self._arnoz_report_id_candidates(effective_cmd, fallback_report_ids=fallback_report_ids)
        if (
            self._arnoz_transport_mode() == "hid"
            and self._is_dudescab_device(selected_device or self._get_selected_arnoz_device(prefer_hid=True))
            and int(effective_cmd) in (100, 101, 102)
        ):
            # Proven path on macOS DudesCab: prefer RID 3 first.
            report_ids = [3] + [rid for rid in report_ids if int(rid) != 3]
        for report_id in report_ids:
            try:
                self.log_queue.put(
                    f"Arnoz TX: cmd={int(command_id)}->{int(effective_cmd)} reportId={int(report_id)} payload={[int(b) for b in (payload or b'')]}"
                )
                self._arnoz_send_framed_command(
                    report_id,
                    int(effective_cmd),
                    payload,
                    selected_device=selected_device,
                    allow_usb_out=allow_usb_out,
                )
                sent_any = True
                if not send_all_report_ids:
                    return
            except Exception as e:
                last_err = e
                self.log_queue.put(
                    f"Arnoz TX miss: cmd={int(command_id)}->{int(effective_cmd)} reportId={int(report_id)} err={e}"
                )
        if sent_any:
            return
        if last_err:
            raise last_err

    def _arnoz_send_command_payload_serial(
        self,
        command_id: int,
        payload: bytes,
        selected_device=None,
        fallback_report_ids=(),
        send_all_report_ids: bool = False,
    ):
        last_err = None
        raw_payload = bytes(payload or b"")
        effective_cmd = self._arnoz_effective_command_id(command_id)
        report_ids = list(self._arnoz_report_id_candidates(effective_cmd, fallback_report_ids=fallback_report_ids))
        # macOS serial transport has no reliable ACK semantics; fan out across known
        # Dude channels so we don't silently stick to a wrong route.
        if int(effective_cmd) in (100, 101, 102):
            for rid in (3, 4, 5, 0):
                if rid not in report_ids:
                    report_ids.append(rid)
        sent_any = False
        ser = None
        port = ""
        try:
            ser, port = self._open_selected_arnoz_serial(selected_device=selected_device)
            for report_id in report_ids:
                try:
                    cmd = int(effective_cmd) & 0xFF
                    rid = int(report_id) & 0xFF
                    payload_len = len(raw_payload) & 0xFF
                    # Mirror HID framed command variants for serial transport.
                    serial_frames = []
                    for part_idx, part_count in ((0, 1), (1, 0)):
                        serial_frames.append(bytes([rid, cmd, part_idx, part_count, payload_len]) + raw_payload)
                    # De-duplicate while preserving order.
                    uniq_frames = []
                    seen = set()
                    for fr in serial_frames:
                        if fr in seen:
                            continue
                        seen.add(fr)
                        uniq_frames.append(fr)
                    for frame in uniq_frames:
                        self.log_queue.put(
                            f"Arnoz SERIAL TX: port={port or getattr(ser, 'port', '')} baud={getattr(ser, 'baudrate', '')} "
                            + f"cmd={int(command_id)}->{int(effective_cmd)} reportId={int(report_id)} bytes={[int(b) for b in frame]}"
                        )
                        ser.write(frame)
                        ser.flush()
                        sent_any = True
                    with contextlib.suppress(Exception):
                        self._arnoz_drain_serial_rx(ser)
                except Exception as e:
                    last_err = e
                    self.log_queue.put(
                        f"Arnoz SERIAL miss: cmd={int(command_id)}->{int(effective_cmd)} reportId={int(report_id)} err={e}"
                    )
                else:
                    if not send_all_report_ids:
                        return
            if sent_any:
                return
        finally:
            if ser is not None:
                with contextlib.suppress(Exception):
                    ser.close()
        if last_err:
            raise last_err

    def _arnoz_effective_ext_id(self):
        if hasattr(self, "arnoz_cmd102_ext"):
            with contextlib.suppress(Exception):
                return int(self.arnoz_cmd102_ext.value())
        return 1

    def _arnoz_cmd102_ext_candidates(self):
        return [self._arnoz_effective_ext_id()]

    def _arnoz_send_cmd102_compat(self, local_port: int, value: int, initialize: bool):
        local = int(max(1, min(65535, local_port)))
        b1, b2 = self._arnoz_port_to_cmd102_mask(local)
        ext = self._arnoz_effective_ext_id()
        # USBPcap capture confirms mask form for MOS'LIGHT tests.
        self.log_queue.put(f"Arnoz Cmd102 compat: mask ext={ext} b1={b1} b2={b2} value={value}")
        self._send_arnoz_cmd102(ext, int(b1), int(b2), int(value), initialize=initialize)

    def _arnoz_send_usb_out_exact_cmd102(self, body: bytes, selected_device=None) -> bool:
        _ensure_pyusb_loaded()
        if usb_core is None or usb_util is None:
            return False
        if len(body) != 4:
            return False
        if self.arnoz_usb_out_disabled:
            return False
        selected = selected_device or self._get_selected_arnoz_device(prefer_hid=False)
        if not selected:
            return False
        vid = self._usb_id_to_int(selected.get("vendor", ""), 0)
        pid = self._usb_id_to_int(selected.get("product", ""), 0)
        if (vid, pid) != (0x2E8A, 0x106F):
            return False

        # Exact frame seen in capture:
        # [03, 66, 00, 01, 04, ext, b1, b2, val] padded to 64 bytes.
        frame = bytes([0x03, 0x66, 0x00, 0x01, 0x04]) + bytes(body)
        if len(frame) < 64:
            frame = frame + (b"\x00" * (64 - len(frame)))

        dev = self._open_selected_ledwiz_usb(selected_device=selected)
        try:
            with contextlib.suppress(Exception):
                dev.set_configuration()
            cfg = dev.get_active_configuration()
            out_eps = []
            for intf in cfg:
                for ep in intf:
                    if usb_util.endpoint_direction(ep.bEndpointAddress) == usb_util.ENDPOINT_OUT:
                        out_eps.append(ep.bEndpointAddress)
            out_eps = sorted(set(out_eps))
            if not out_eps:
                return False
            # Prefer EP3 first (from capture).
            ordered = []
            if 0x03 in out_eps:
                ordered.append(0x03)
            for ep in out_eps:
                if ep not in ordered:
                    ordered.append(ep)
            last_err = None
            for ep in ordered:
                try:
                    dev.write(ep, frame, timeout=400)
                    self.log_queue.put(f"Arnoz exact USB OUT ok: ep=0x{int(ep):02x} len={len(frame)}")
                    return True
                except Exception as e:
                    last_err = e
                    self.log_queue.put(f"Arnoz exact USB OUT miss: ep=0x{int(ep):02x} err={e}")
            if last_err is not None:
                err_txt = str(last_err).lower()
                if (
                    "access denied" in err_txt
                    or "errno 13" in err_txt
                    or "permission" in err_txt
                    or "timed out" in err_txt
                    or "errno 60" in err_txt
                ):
                    self.arnoz_usb_out_disabled = True
                    self.log_queue.put("Arnoz exact USB OUT disabled for this session after endpoint failure.")
                raise last_err
            return False
        finally:
            with contextlib.suppress(Exception):
                usb_util.dispose_resources(dev)

    def _arnoz_port_to_cmd102_mask(self, local_port: int):
        p = max(1, min(16, int(local_port)))
        idx = p - 1
        if idx < 8:
            return (1 << idx), 0
        return 0, (1 << (idx - 8))

    def _arnoz_global_to_local_port(self, global_port: int):
        try:
            board_key = self.arnoz_board_combo.currentData() if hasattr(self, "arnoz_board_combo") else "moslight16"
            profile = self._arnoz_board_profiles().get(board_key) or self._arnoz_board_profiles()["moslight16"]
            max_local = int(profile.get("max_port", 16))
            first_output = self._arnoz_global_port(1)
            local = int(global_port) - int(first_output) + 1
            if 1 <= local <= max_local:
                return local
        except Exception:
            pass
        return None

    def _arnoz_send_framed_command(self, report_id: int, command_ids, payload: bytes, selected_device=None, allow_usb_out: bool = True):
        if isinstance(command_ids, int):
            command_ids = [command_ids]
        raw_payload = bytes(payload or b"")
        self.log_queue.put(
            "Arnoz HID framed send: "
            + f"RID={report_id} CMD={list(command_ids)} PAYLOAD={[int(b) for b in raw_payload]}"
        )
        reports = []
        # Build payload exactly like DudesCabHid.SendReport:
        # [ReportID, Command, PartIndex, PartCount, PartLen, ...Payload]
        for cmd in command_ids:
            for part_idx, part_count in ((0, 1), (1, 0)):
                frame = bytes(
                    [
                        report_id & 0xFF,
                        cmd & 0xFF,
                        part_idx & 0xFF,
                        part_count & 0xFF,
                        len(raw_payload) & 0xFF,
                    ]
                ) + raw_payload
                reports.append(frame)
        # Remove duplicates while preserving order.
        uniq = []
        seen = set()
        for rep in reports:
            if rep in seen:
                continue
            seen.add(rep)
            uniq.append(rep)
        reports = uniq
        self._send_arnoz_reports(reports, selected_device=selected_device, allow_usb_out=allow_usb_out)

    def _arnoz_send_usb_out_reports(self, reports, selected_device=None):
        _ensure_pyusb_loaded()
        if usb_core is None or usb_util is None:
            raise RuntimeError("PyUSB backend unavailable.")
        dev = self._open_selected_ledwiz_usb(selected_device=selected_device)
        success_count = 0
        last_error = None
        try:
            with contextlib.suppress(Exception):
                dev.set_configuration()
            cfg = dev.get_active_configuration()
            out_eps = []
            for intf in cfg:
                for ep in intf:
                    if usb_util.endpoint_direction(ep.bEndpointAddress) == usb_util.ENDPOINT_OUT:
                        out_eps.append(ep.bEndpointAddress)
            out_eps = sorted(set(out_eps))
            if not out_eps:
                raise RuntimeError("No USB OUT endpoints found.")
            for ep_addr in out_eps:
                for report in reports:
                    payload = bytes(report)
                    if not payload:
                        continue
                    try:
                        dev.write(ep_addr, payload, timeout=700)
                        success_count += 1
                        self.log_queue.put(
                            f"Arnoz USB OUT write ok: ep=0x{int(ep_addr):02X} len={len(payload)}"
                        )
                    except Exception as e:
                        last_error = e
            if success_count <= 0:
                raise RuntimeError(f"USB OUT write failed ({last_error}).")
            return success_count
        finally:
            with contextlib.suppress(Exception):
                usb_util.dispose_resources(dev)

    def _send_arnoz_reports(self, reports, selected_device=None, allow_usb_out: bool = True):
        # Use both paths: IOHID SetReport and USB OUT endpoint writes.
        # Some firmware builds respond only to one transport.
        iokit_ok = False
        iokit_error = None
        selected = selected_device or self._get_selected_arnoz_device(prefer_hid=True)
        is_dude = self._is_dudescab_device(selected)
        preferred_iface = None
        if selected is not None:
            with contextlib.suppress(Exception):
                iface = self._device_interface_number(selected)
                if iface >= 0:
                    preferred_iface = iface
        # If DudesCab HID row has no concrete interface, broadcast to all HID
        # interfaces so iface 3 (outputs) still receives the report.
        broadcast_all = (not is_dude) or (is_dude and preferred_iface is None)
        strict_report_id = not (is_dude and preferred_iface is None)
        try:
            self._try_send_ledwiz_state_mask_iokit(
                reports,
                selected_device=selected_device,
                broadcast_all=broadcast_all,
                strict_report_id=strict_report_id,
                prefer_feature_reports=True,
                preferred_interface=preferred_iface,
            )
            iokit_ok = True
            self.log_queue.put("Arnoz HID write ok (IOHID SetReport).")
        except Exception as e:
            iokit_error = e
            self.log_queue.put(f"Arnoz HID write miss: {e}")

        usb_ok = False
        usb_error = None
        if allow_usb_out and not self.arnoz_usb_out_disabled:
            try:
                sent = self._arnoz_send_usb_out_reports(reports, selected_device=selected_device)
                usb_ok = sent > 0
                if usb_ok:
                    self.log_queue.put(f"Arnoz USB OUT writes sent: {sent}")
            except Exception as e:
                usb_error = e
                self.log_queue.put(f"Arnoz USB OUT miss: {e}")
                err_txt = str(e).lower()
                if "access denied" in err_txt or "errno 13" in err_txt or "permission" in err_txt:
                    self.arnoz_usb_out_disabled = True
                    self.log_queue.put("Arnoz USB OUT disabled for this session after permission error.")

        if iokit_ok or usb_ok:
            return

        raise RuntimeError(
            "Arnoz write failed on HID and USB paths. "
            + f"HID: {iokit_error}; USB: {usb_error}"
        )

    def _arnoz_initialize_session(self, selected_device=None):
        selected = selected_device or self._get_selected_arnoz_device()
        if not selected:
            raise RuntimeError("No Arnoz board selected. Click Detect first.")
        is_dude_hid = self._is_dudescab_device(selected) and self._arnoz_transport_mode() == "hid"
        common_fallback = (3,) if is_dude_hid else (4, 0)
        info100_fallback = (3,) if is_dude_hid else (4,)
        info101_fallback = (3,) if is_dude_hid else (5, 4)
        # Keep init minimal and stable.
        with contextlib.suppress(Exception):
            self._arnoz_send_command_payload(2, bytes([1]), selected_device=selected, fallback_report_ids=common_fallback)
        with contextlib.suppress(Exception):
            self._arnoz_send_command_payload(1, b"", selected_device=selected, fallback_report_ids=common_fallback)
        with contextlib.suppress(Exception):
            self._arnoz_send_command_payload(3, b"", selected_device=selected, fallback_report_ids=common_fallback)
        with contextlib.suppress(Exception):
            self._arnoz_send_command_payload(9, bytes([1]), selected_device=selected, fallback_report_ids=common_fallback)
        with contextlib.suppress(Exception):
            self._arnoz_send_command_payload(100, b"", selected_device=selected, fallback_report_ids=info100_fallback)
        with contextlib.suppress(Exception):
            self._arnoz_send_command_payload(101, b"", selected_device=selected, fallback_report_ids=info101_fallback)

    def _pulse_arnoz_cmd102(self):
        ext = int(self.arnoz_cmd102_ext.value()) if hasattr(self, "arnoz_cmd102_ext") else 1
        b1 = int(self.arnoz_cmd102_b1.value()) if hasattr(self, "arnoz_cmd102_b1") else 0
        b2 = int(self.arnoz_cmd102_b2.value()) if hasattr(self, "arnoz_cmd102_b2") else 128
        val = int(self.arnoz_cmd102_val.value()) if hasattr(self, "arnoz_cmd102_val") else 255
        pulse_ms = int(self.arnoz_pulse_ms.value()) if hasattr(self, "arnoz_pulse_ms") else 300
        try:
            self.log_queue.put(f"Arnoz Cmd102 pulse x1: [{ext},{b1},{b2},{val}]")
            for cycle in range(1, 2):
                self.log_queue.put(f"Arnoz Cmd102 cycle {cycle}/1 ON: [{ext},{b1},{b2},{val}]")
                self._send_arnoz_cmd102(ext, b1, b2, val, initialize=(cycle == 1))
                QApplication.processEvents()
                time.sleep(max(0.03, pulse_ms / 1000.0))
                self.log_queue.put(f"Arnoz Cmd102 cycle {cycle}/1 OFF: [{ext},{b1},{b2},0]")
                self._send_arnoz_cmd102(ext, b1, b2, 0, initialize=False)
                QApplication.processEvents()
                time.sleep(0.08)
        except Exception as e:
            self.log_queue.put(f"Arnoz Cmd102 failed: {e}")
            QMessageBox.warning(self, "Arnoz Cmd102", f"Failed to send Cmd102 pulse.\n\n{e}")

    def _finish_arnoz_cmd102(self, ext: int, b1: int, b2: int):
        try:
            self.log_queue.put(f"Arnoz Cmd102 OFF: [{ext},{b1},{b2},0]")
            self._send_arnoz_cmd102(ext, b1, b2, 0, initialize=False)
        except Exception as e:
            self.log_queue.put(f"Arnoz Cmd102 finish failed: {e}")

    def _sweep_arnoz_cmd102(self):
        pulse_ms = int(self.arnoz_pulse_ms.value()) if hasattr(self, "arnoz_pulse_ms") else 300
        # Safe Windows-like sweep set (extension 1 only).
        patterns = [
            (1, 0, 128, 255),
            (1, 0, 64, 255),
            (1, 128, 0, 255),
            (1, 64, 0, 255),
        ]
        try:
            self.log_queue.put("Arnoz Cmd102 sweep: START")
            for idx, (ext, b1, b2, val) in enumerate(patterns, 1):
                self.log_queue.put(f"Arnoz Cmd102 sweep step {idx}/{len(patterns)} ON: [{ext},{b1},{b2},{val}]")
                self._send_arnoz_cmd102(ext, b1, b2, val, initialize=(idx == 1))
                QApplication.processEvents()
                time.sleep(max(0.04, pulse_ms / 1000.0))
                self.log_queue.put(f"Arnoz Cmd102 sweep step {idx}/{len(patterns)} OFF: [{ext},{b1},{b2},0]")
                self._send_arnoz_cmd102(ext, b1, b2, 0, initialize=False)
                QApplication.processEvents()
                time.sleep(0.08)
            self.log_queue.put("Arnoz Cmd102 sweep: DONE")
            QMessageBox.information(
                self,
                "Arnoz Cmd102 Sweep",
                "Sweep finished.\n\nDid any MOS'LIGHT output blink?\nIf yes, report which step number from the log.",
            )
        except Exception as e:
            self.log_queue.put(f"Arnoz Cmd102 sweep failed: {e}")
            QMessageBox.warning(self, "Arnoz Cmd102 Sweep", f"Sweep failed.\n\n{e}")

    def _finish_arnoz_pulse(self, port: int, selected_device):
        try:
            local = self._arnoz_global_to_local_port(port)
            if local is not None:
                self._arnoz_send_cmd102_compat(local, 0, initialize=False)
            else:
                self._try_send_ledwiz_state_mask(0, selected_device=selected_device, iokit_only=True)
            self.log_queue.put(f"Arnoz test complete: port {port} off")
        except Exception as e:
            self.log_queue.put(f"Arnoz pulse finish failed (port {port}): {e}")

    def _test_arnoz_all_outputs(self, on: bool):
        selected = self._get_selected_arnoz_device()
        if not selected:
            QMessageBox.warning(self, "Arnoz Output Test", "No Arnoz board selected. Click Detect first.")
            return
        board_key = self.arnoz_board_combo.currentData() if hasattr(self, "arnoz_board_combo") else "moslight16"
        profile = self._arnoz_board_profiles().get(board_key) or self._arnoz_board_profiles()["moslight16"]
        max_local = int(profile.get("max_port", 16))
        first_output = self._arnoz_global_port(1)
        last_output = self._arnoz_global_port(max_local)
        if first_output < 1 or last_output > 32:
            msg = (
                f"Current mapped range is DOF outputs {first_output}-{last_output}.\n"
                "All On/Off in this tester currently supports mapped outputs within 1-32 only."
            )
            self.log_queue.put(f"Arnoz all-{'on' if on else 'off'} skipped: range {first_output}-{last_output}")
            QMessageBox.warning(self, "Arnoz Output Test", msg)
            return
        try:
            # Keep all-on/off testing quiet: avoid session init chatter that can trip board error mode.
            value = 255 if on else 0
            for local in range(1, max_local + 1):
                b1, b2 = self._arnoz_port_to_cmd102_mask(local)
                self._send_arnoz_cmd102(self._arnoz_effective_ext_id(), b1, b2, value, initialize=False)
            self.log_queue.put(
                f"Arnoz: mapped outputs {first_output}-{last_output} set {'ON' if on else 'OFF'}."
            )
        except Exception as e:
            self.log_queue.put(f"Arnoz all-{'on' if on else 'off'} failed: {e}")
            QMessageBox.warning(
                self,
                "Arnoz Output Test",
                f"Failed to set outputs {first_output}-{last_output} {'on' if on else 'off'}.\n\n{e}",
            )

    def _collect_serial_port_details(self):
        details = []
        if serial_list_ports is not None:
            with contextlib.suppress(Exception):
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

    def _looks_like_pico_usb_device(self, dev):
        name = (dev.get("name", "") or "").lower()
        manufacturer = (dev.get("manufacturer", "") or "").lower()
        path = (dev.get("path", "") or "").lower()
        vendor = self._normalize_usb_id_token(dev.get("vendor", ""))
        product = self._normalize_usb_id_token(dev.get("product", ""))
        haystack = f"{name} {manufacturer} {path}"
        if any(token in haystack for token in ("pico", "rp2040", "raspberry pi")):
            return True
        if vendor == "0x2e8a":  # Raspberry Pi
            return True
        if vendor == "0x1209" and product == "0xeaeb":  # Pinscape Pico feedback HID
            return True
        if vendor == "0x239a" and product:  # Common RP2040 variants
            return True
        return False

    def _collect_pico_usb_devices(self):
        devices = self._collect_usb_devices_by_tokens()
        return [dev for dev in devices if self._looks_like_pico_usb_device(dev)]

    def _looks_like_teensy_usb_device(self, dev):
        if self._looks_like_pico_usb_device(dev):
            return False
        name = (dev.get("name", "") or "").lower()
        manufacturer = (dev.get("manufacturer", "") or "").lower()
        path = (dev.get("path", "") or "").lower()
        vendor = self._normalize_usb_id_token(dev.get("vendor", ""))
        haystack = f"{name} {manufacturer} {path}"
        if vendor == "0x16c0":  # PJRC / Teensy
            return True
        if any(token in haystack for token in ("teensy", "pjrc")):
            return True
        return False

    def _looks_like_wemos_usb_device(self, dev):
        if self._looks_like_pico_usb_device(dev):
            return False
        name = (dev.get("name", "") or "").lower()
        manufacturer = (dev.get("manufacturer", "") or "").lower()
        path = (dev.get("path", "") or "").lower()
        vendor = self._normalize_usb_id_token(dev.get("vendor", ""))
        product = self._normalize_usb_id_token(dev.get("product", ""))
        haystack = f"{name} {manufacturer} {path}"
        # Common USB bridge / native USB IDs seen on Wemos/ESP boards.
        if vendor in ("0x1a86", "0x10c4", "0x0403", "0x303a"):
            return True
        if vendor == "0x6790" and product:  # CH9102 variants occasionally report this vendor
            return True
        if any(
            token in haystack
            for token in (
                "wemos",
                "d1 mini",
                "esp8266",
                "esp32",
                "ch340",
                "wch",
                "cp210",
                "silicon labs",
                "usb serial",
            )
        ):
            return True
        return False

    def _match_serial_port_for_device(self, dev, port_details):
        serial_hint = self._serial_norm(dev.get("serial", ""))
        vid_hint = self._usb_id_to_int(dev.get("vendor", ""), 0)
        pid_hint = self._usb_id_to_int(dev.get("product", ""), 0)
        best_port = ""
        best_score = -1
        for pd in port_details:
            device = (pd.get("device", "") or "").strip()
            if not device:
                continue
            score = 0
            pd_serial = self._serial_norm(pd.get("serial", ""))
            if serial_hint and pd_serial and serial_hint == pd_serial:
                score += 8
            pd_vid = pd.get("vid", None)
            pd_pid = pd.get("pid", None)
            if vid_hint and pid_hint and pd_vid is not None and pd_pid is not None:
                if int(pd_vid) == int(vid_hint) and int(pd_pid) == int(pid_hint):
                    score += 5
            desc = (pd.get("description", "") or "").lower()
            if any(token in desc for token in ("pico", "rp2040", "usbmodem", "usb serial")):
                score += 2
            if serial_hint and serial_hint in device.lower():
                score += 2
            if score > best_score:
                best_score = score
                best_port = device
        return best_port if best_score > 0 else ""

    def _pico_device_label(self, dev):
        name = dev.get("name", "Unknown")
        vendor = self._normalize_usb_id_token(dev.get("vendor", "")) or "unknown"
        product = self._normalize_usb_id_token(dev.get("product", "")) or "unknown"
        return f"{name} [{vendor}:{product}]"

    def _add_manual_pico_device(self):
        port = (self.pico_manual_port.text() or "").strip()
        if not port:
            QMessageBox.information(self, "Pico Manual Port", "Enter a serial port path first.")
            return
        dev = {
            "name": "Manual Pico Serial",
            "vendor": "Unknown",
            "product": "Unknown",
            "serial": "Manual",
            "manufacturer": "Manual",
            "path": port,
            "location_id": "Manual",
            "version": "Unknown",
            "speed": "Unknown",
            "serial_port": port,
        }
        self.pico_detected_devices.append(dev)
        self.pico_device_combo.addItem(self._pico_device_label(dev), dev)
        self.pico_device_combo.setCurrentIndex(max(0, self.pico_device_combo.count() - 1))
        self._set_detect_status(self.pico_detect_status, f"Manual: {port}", True)
        self.log_queue.put(f"Pico manual device added: {port}")

    def _autofill_pico_manual_port(self):
        ports = serial_ports()
        if not ports:
            QMessageBox.information(self, "Pico Manual Port", "No serial ports found.")
            return
        preferred = ""
        for p in ports:
            low = p.lower()
            if "usbmodem" in low or "usbserial" in low:
                preferred = p
                break
        if not preferred:
            preferred = self._best_serial_port(ports)
        self.pico_manual_port.setText(preferred)
        self._set_detect_status(self.pico_detect_status, f"Manual candidate: {preferred}", True)

    def _is_pinscape_pico_device(self, dev):
        vendor = self._normalize_usb_id_token(dev.get("vendor", ""))
        product = self._normalize_usb_id_token(dev.get("product", ""))
        if vendor == "0x1209" and product == "0xeaeb":
            return True
        name = (dev.get("name", "") or "").lower()
        manufacturer = (dev.get("manufacturer", "") or "").lower()
        path = (dev.get("path", "") or "").lower()
        if "pinscape" in name or "pinscape" in manufacturer or "pinscape" in path:
            return True
        return False

    def _detect_pico_devices(self):
        devices = self._collect_pico_usb_devices()
        ports = self._collect_serial_port_details()
        hid_devices = []
        if sys.platform == "darwin":
            with contextlib.suppress(Exception):
                hid_devices = self._collect_hid_devices_macos()

        enriched = []
        for dev in devices:
            row = dict(dev)
            row["serial_port"] = self._match_serial_port_for_device(dev, ports)
            enriched.append(row)

        # Add serial-only candidates only when no Pico USB entry was found.
        # This avoids duplicate/phantom entries when a real Pico is already detected.
        if not enriched:
            seen_ports = {(d.get("serial_port", "") or "").strip() for d in enriched}
            for p in ports:
                port_dev = (p.get("device", "") or "").strip()
                if not port_dev or port_dev in seen_ports:
                    continue
                p_vid = f"0x{int(p['vid']) & 0xFFFF:04x}" if p.get("vid") is not None else "Unknown"
                p_pid = f"0x{int(p['pid']) & 0xFFFF:04x}" if p.get("pid") is not None else "Unknown"
                row = {
                    "name": p.get("description") or "Serial Device",
                    "vendor": p_vid,
                    "product": p_pid,
                    "serial": p.get("serial") or "Unknown",
                    "manufacturer": p.get("manufacturer") or "Unknown",
                    "path": p.get("device") or "Unknown",
                    "location_id": "Unknown",
                    "version": "Unknown",
                    "speed": "Unknown",
                    "serial_port": p.get("device") or "",
                }
                # Keep fallback list focused on likely Pico/RP2040 serial candidates.
                if self._looks_like_pico_usb_device(row):
                    enriched.append(row)

        # Also include HID-only candidates (VirtuaTilt/Arnoz-style boards may expose HID without serial).
        seen_hid = {
            (
                self._normalize_usb_id_token(d.get("vendor", "")),
                self._normalize_usb_id_token(d.get("product", "")),
                self._serial_norm(d.get("serial", "")),
                (d.get("path", "") or "").strip().lower(),
            )
            for d in enriched
        }
        for d in hid_devices:
            if not self._looks_like_pico_usb_device(d):
                continue
            vendor = self._normalize_usb_id_token(d.get("vendor", ""))
            if vendor in ("0x05ac", "0x004c"):  # skip Apple internal HID devices
                continue
            key = (
                vendor,
                self._normalize_usb_id_token(d.get("product", "")),
                self._serial_norm(d.get("serial", "")),
                (d.get("path", "") or "").strip().lower(),
            )
            if key in seen_hid:
                continue
            seen_hid.add(key)
            row = dict(d)
            row["serial_port"] = ""
            enriched.append(row)

        # Last-resort fallback: include generic USB devices so user can still select/test
        # boards that do not expose expected Pico/Pinscape metadata on macOS.
        if not enriched:
            all_usb = self._collect_usb_devices_by_tokens()
            for d in all_usb:
                vendor = self._normalize_usb_id_token(d.get("vendor", ""))
                if vendor in ("0x05ac", "0x004c"):  # skip Apple internal
                    continue
                row = dict(d)
                row["serial_port"] = ""
                enriched.append(row)
                if len(enriched) >= 24:
                    break

        # Final de-dup across USB + HID + serial-enriched candidates.
        # Prefer one entry per physical unit (VID:PID + serial), while keeping
        # useful metadata such as a resolved serial port.
        deduped = []
        dedupe_index = {}
        for row in enriched:
            vendor = self._normalize_usb_id_token(row.get("vendor", ""))
            product = self._normalize_usb_id_token(row.get("product", ""))
            serial_norm = self._serial_norm(row.get("serial", ""))
            serial_port = (row.get("serial_port", "") or "").strip().lower()
            path_norm = (row.get("path", "") or "").strip().lower()
            if vendor and product and serial_norm:
                key = ("usb", vendor, product, serial_norm)
            elif serial_port:
                key = ("port", serial_port)
            else:
                key = ("path", vendor, product, path_norm)

            idx = dedupe_index.get(key)
            if idx is None:
                dedupe_index[key] = len(deduped)
                deduped.append(dict(row))
                continue

            keep = deduped[idx]
            for fld in ("name", "manufacturer", "path", "location_id", "version", "speed", "serial"):
                cur = str(keep.get(fld, "") or "").strip()
                new = str(row.get(fld, "") or "").strip()
                if (not cur or cur.lower() == "unknown") and new and new.lower() != "unknown":
                    keep[fld] = row.get(fld)
            if not (keep.get("serial_port", "") or "").strip() and serial_port:
                keep["serial_port"] = row.get("serial_port", "")
            deduped[idx] = keep

        enriched = deduped

        self.pico_detected_devices = enriched
        self.pico_device_combo.clear()
        if not enriched:
            self._set_detect_status(self.pico_detect_status, "Not Detected", False)
            if hasattr(self, "pico_detect_summary"):
                self.pico_detect_summary.setText("No Pico/RP2040 USB devices found.")
            self.log_queue.put("Pico detect: no matching USB devices found.")
            return

        for idx, dev in enumerate(enriched, 1):
            self.pico_device_combo.addItem(self._pico_device_label(dev), dev)

        self._set_detect_status(self.pico_detect_status, f"Detected: {len(enriched)} device(s)", True)
        if hasattr(self, "pico_detect_summary"):
            self.pico_detect_summary.setText(f"Detected {len(enriched)} device(s).")
        if any(self._is_pinscape_pico_device(d) for d in enriched):
            self.pico_protocol.setCurrentText("Pinscape HID (Advanced)")
        self.log_queue.put(f"Pico detect: found {len(enriched)} device(s).")

    def _refresh_pico_port_buttons(self):
        if not hasattr(self, "pico_ports_layout"):
            return
        while self.pico_ports_layout.count():
            item = self.pico_ports_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.pico_port_buttons = []
        count = int(self.pico_port_count.value()) if hasattr(self, "pico_port_count") else 32
        rows = (count + 7) // 8
        port = 1
        for _row_idx in range(rows):
            row = QHBoxLayout()
            row.setSpacing(4)
            for _col_idx in range(8):
                if port > count:
                    break
                btn = QPushButton(f"Port {port}")
                btn.setToolTip(f"Pulse Pico output port {port}")
                btn.clicked.connect(lambda _checked=False, n=port: self._test_pico_output_port(n))
                row.addWidget(btn)
                self.pico_port_buttons.append(btn)
                port += 1
            row.addStretch(1)
            self.pico_ports_layout.addLayout(row)
        self.pico_ports_layout.addStretch(1)

    def _refresh_pinscape_port_buttons(self):
        if not hasattr(self, "pinscape_ports_layout"):
            return
        while self.pinscape_ports_layout.count():
            item = self.pinscape_ports_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.pinscape_port_buttons = []
        self.pinscape_port_label_combos = []
        count = int(getattr(self, "pinscape_port_count_value", 32))
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(4)
        for idx, port in enumerate(range(1, count + 1)):
            entry = QWidget()
            row = QHBoxLayout(entry)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(6)
            btn = QPushButton(f"Port {port}")
            btn.setToolTip(f"Pulse Pinscape output port {port}")
            btn.setMinimumWidth(72)
            btn.clicked.connect(lambda _checked=False, n=port: self._test_pinscape_output_port(n))
            row.addWidget(btn)
            combo = self._make_pinscape_role_combo(self.pinscape_output_assignments.get(port, ""), output_mode=True)
            combo.setMinimumWidth(140)
            combo.currentTextChanged.connect(lambda text, n=port: self._set_pinscape_output_assignment(n, text))
            row.addWidget(combo, 1)
            grid.addWidget(entry, idx // 2, idx % 2)
            self.pinscape_port_buttons.append(btn)
            self.pinscape_port_label_combos.append(combo)
        self.pinscape_ports_layout.addLayout(grid)
        self.pinscape_ports_layout.addStretch(1)
        self._refresh_pinscape_output_legend()

    def _decode_cmd_template(self, template: str, port: int, value: int):
        txt = (template or "").replace("\\r", "\r").replace("\\n", "\n")
        with contextlib.suppress(Exception):
            txt = txt.format(port=int(port), value=int(value))
        return txt.encode("utf-8", errors="ignore")

    def _update_pico_loaded_json_title(self):
        if not hasattr(self, "pico_loaded_json_title") or not hasattr(self, "pico_fw_json_path"):
            return
        raw = (self.pico_fw_json_path.text() or "").strip()
        if not raw:
            self.pico_loaded_json_title.setText("Loaded JSON: (none)")
            return
        name = Path(raw).name or raw
        self.pico_loaded_json_title.setText(f"Loaded JSON: {name}")

    def _set_pico_loaded_json_title(self, label: str):
        if not hasattr(self, "pico_loaded_json_title"):
            return
        txt = (label or "").strip() or "(none)"
        self.pico_loaded_json_title.setText(f"Loaded JSON: {txt}")

    def _clear_pico_logs(self):
        if hasattr(self, "pico_log"):
            self.pico_log.clear()
        if hasattr(self, "log"):
            self.log.clear()
        if self.log_popup_text is not None:
            self.log_popup_text.clear()
        self.log_queue.put("Pico log cleared.")

    def _browse_pico_firmware_json(self):
        path, _ = QFileDialog.getOpenFileName(self, "Select Pico Config JSON", "", "JSON Files (*.json);;All Files (*)")
        if not path:
            return
        self.pico_fw_json_path.setText(path)

    def _read_pico_firmware_json(self):
        path = self.pico_fw_json_path.text().strip()
        if not path:
            raise RuntimeError("Select a config JSON file first.")
        p = Path(path)
        if not p.exists() or not p.is_file():
            raise RuntimeError(f"Config JSON not found: {path}")
        raw = p.read_text(encoding="utf-8")
        data = None
        parse_error = ""
        try:
            data = json.loads(raw)
        except Exception as e:
            parse_error = str(e)
            with contextlib.suppress(Exception):
                data = self._parse_relaxed_json_like(raw)
        return p, raw, data, parse_error

    def _guess_latest_pico_uf2(self):
        downloads = Path.home() / "Downloads"
        if not downloads.exists():
            return ""
        candidates = []
        for p in downloads.glob("*.uf2"):
            name_low = p.name.lower()
            if "pico" in name_low or "pinscape" in name_low or "rp2040" in name_low:
                candidates.append(p)
        if not candidates:
            return ""
        latest = max(candidates, key=lambda x: x.stat().st_mtime)
        return str(latest)

    def _browse_pico_uf2_firmware(self):
        path, _ = QFileDialog.getOpenFileName(self, "Select Pico UF2 Firmware", "", "UF2 Files (*.uf2);;All Files (*)")
        if not path:
            return
        self.pico_uf2_path.setText(path)

    def _browse_pico_bootsel_drive(self):
        path = QFileDialog.getExistingDirectory(self, "Select BOOTSEL Drive")
        if not path:
            return
        self.pico_bootsel_path.setText(path)

    def _detect_pico_bootsel_drive(self):
        mounts = self._find_pico_bootsel_mounts()
        if not mounts:
            QMessageBox.information(
                self,
                "Detect BOOTSEL",
                "No BOOTSEL drive found.\n\nHold BOOTSEL while plugging in the Pico. "
                'A drive named "RPI-RP2" should appear.',
            )
            return
        chosen = mounts[0]
        self.pico_bootsel_path.setText(chosen)
        if len(mounts) > 1:
            self.log_queue.put(f"Multiple BOOTSEL drives found: {', '.join(mounts)}")

    def _find_pico_bootsel_mounts(self):
        mounts = []

        def add_path(p):
            if not p:
                return
            path = str(p)
            if path not in mounts and os.path.isdir(path):
                mounts.append(path)

        def is_bootsel_name(name: str):
            low = (name or "").lower()
            return "rpi-rp2" in low or "picoboot" in low or "rp2040" in low or low == "pico"

        if sys.platform == "darwin":
            base = Path("/Volumes")
            if base.exists():
                for child in base.iterdir():
                    if child.is_dir() and is_bootsel_name(child.name):
                        add_path(child)
        elif sys.platform.startswith("linux"):
            user = (os.environ.get("USER") or "").strip()
            bases = []
            if user:
                bases.extend([Path("/media") / user, Path("/run/media") / user])
            bases.extend([Path("/media"), Path("/run/media"), Path("/mnt")])
            for base in bases:
                if not base.exists():
                    continue
                with contextlib.suppress(Exception):
                    for child in base.iterdir():
                        if child.is_dir() and is_bootsel_name(child.name):
                            add_path(child)
        elif sys.platform == "win32":
            try:
                kernel32 = ctypes.windll.kernel32
                mask = kernel32.GetLogicalDrives()
                for i in range(26):
                    if not (mask & (1 << i)):
                        continue
                    drive = f"{chr(65 + i)}:\\"
                    vol_name = ctypes.create_unicode_buffer(260)
                    fs_name = ctypes.create_unicode_buffer(260)
                    serial_num = ctypes.c_uint32()
                    max_comp = ctypes.c_uint32()
                    flags = ctypes.c_uint32()
                    ok = kernel32.GetVolumeInformationW(
                        ctypes.c_wchar_p(drive),
                        vol_name,
                        260,
                        ctypes.byref(serial_num),
                        ctypes.byref(max_comp),
                        ctypes.byref(flags),
                        fs_name,
                        260,
                    )
                    if ok and is_bootsel_name(vol_name.value):
                        add_path(drive)
            except Exception:
                pass

        return mounts

    def _flash_pico_uf2(self):
        uf2_path = (self.pico_uf2_path.text() or "").strip()
        if not uf2_path:
            QMessageBox.information(self, "Flash UF2", "Select a UF2 firmware file first.")
            return
        p = Path(uf2_path)
        if not p.exists() or not p.is_file():
            QMessageBox.warning(self, "Flash UF2", f"UF2 file not found:\n{uf2_path}")
            return
        if p.suffix.lower() != ".uf2":
            QMessageBox.warning(self, "Flash UF2", "Selected file is not a .uf2 firmware file.")
            return

        target = (self.pico_bootsel_path.text() or "").strip()
        if not target:
            mounts = self._find_pico_bootsel_mounts()
            if mounts:
                target = mounts[0]
                self.pico_bootsel_path.setText(target)
        if not target or not os.path.isdir(target):
            QMessageBox.warning(
                self,
                "Flash UF2",
                "BOOTSEL drive not found.\n\nHold BOOTSEL while plugging in the Pico. "
                'A drive named "RPI-RP2" should appear.',
            )
            return

        self.active_flash_target = "pico"
        if hasattr(self, "pico_log"):
            self.pico_log.clear()

        def task():
            try:
                self.log_queue.put("=== Pico UF2 Flash ===")
                self.log_queue.put(f"UF2 file: {p}")
                self.log_queue.put(f"BOOTSEL drive: {target}")
                dest = Path(target) / p.name
                shutil.copy2(p, dest)
                self.log_queue.put(f"Copied UF2 to {dest}")
                time.sleep(0.35)
                self.log_queue.put(UI_PICO_FLASH_SUCCESS_TOKEN)
            except Exception as e:
                self.log_queue.put(f"Pico UF2 flash FAILED: {e}")
                self.log_queue.put(f"{UI_PICO_FLASH_FAIL_PREFIX}{e}")

        self._run_async(task)

    def _read_pico_firmware_info(self):
        self.active_flash_target = "pico"
        if hasattr(self, "pico_log"):
            self.pico_log.clear()

        def task():
            self.log_queue.put("=== Pico Firmware Info ===")
            try:
                info = self._query_pico_device_id()
                selected = self.pico_device_combo.currentData() or {}
                lines = [
                    f"USB Name: {selected.get('name', 'Unknown')}",
                    f"USB VID:PID: {self._normalize_usb_id_token(selected.get('vendor', ''))}:{self._normalize_usb_id_token(selected.get('product', ''))}",
                    f"USB Serial: {selected.get('serial', 'Unknown')}",
                    f"USB Manufacturer: {selected.get('manufacturer', 'Unknown')}",
                    "",
                    f"Unit Number: {info.get('unit_no', 'Unknown')}",
                    f"Unit Name: {info.get('unit_name', 'Unknown')}",
                    f"Protocol Version: {info.get('protocol_version', 'Unknown')}",
                    f"Hardware ID: {info.get('hardware_id', 'Unknown')}",
                    f"Output Ports: {info.get('num_outputs', 'Unknown')}",
                    f"Plunger Type: {info.get('plunger_type', 'Unknown')}",
                    "",
                    "Note: Pinscape Pico does not always expose a human-readable firmware version. "
                    "Protocol version is the closest available identifier.",
                ]
                text = "\n".join(lines)
                for line in lines:
                    self.log_queue.put(line)
                self.log_queue.put((UI_SHOW_TEXT_DIALOG, "Pico Firmware Info", text, "Firmware Info"))
            except Exception as e:
                msg = (
                    f"Could not read firmware info.\n\n{e}\n\n"
                    "Tips:\n"
                    "- Click Detect Pico USB first.\n"
                    "- Close VPX/DOF apps that may own the HID interface.\n"
                    "- On macOS, HID access may require running the app from Terminal with sudo."
                )
                self.log_queue.put(msg)
                self.log_queue.put((UI_SHOW_INFO_DIALOG, "Pico Firmware Info", msg))

        self._run_async(task)

    def _query_pico_device_id(self):
        if sys.platform == "darwin":
            return self._pico_hid_query_device_id_iokit()
        raise RuntimeError("Firmware info query is supported on macOS only in this build.")

    def _parse_pico_device_id_report(self, data: bytes):
        if not data:
            return None
        cmd_idx = None
        if len(data) >= 2 and data[1] == 0x01:
            cmd_idx = 1
        elif len(data) >= 1 and data[0] == 0x01:
            cmd_idx = 0
        if cmd_idx is None:
            return None
        if len(data) < cmd_idx + 48:
            return None
        unit_no = int(data[cmd_idx + 1])
        name_bytes = bytes(data[cmd_idx + 2 : cmd_idx + 34])
        unit_name = name_bytes.split(b"\x00", 1)[0].decode("utf-8", errors="ignore").strip() or "Unknown"
        protocol_version = int(data[cmd_idx + 34]) | (int(data[cmd_idx + 35]) << 8)
        hardware_id = "".join(f"{int(b):02X}" for b in data[cmd_idx + 36 : cmd_idx + 44])
        num_outputs = int(data[cmd_idx + 44]) | (int(data[cmd_idx + 45]) << 8)
        plunger_type = int(data[cmd_idx + 46]) | (int(data[cmd_idx + 47]) << 8)
        return {
            "unit_no": unit_no,
            "unit_name": unit_name,
            "protocol_version": protocol_version,
            "hardware_id": hardware_id,
            "num_outputs": num_outputs,
            "plunger_type": plunger_type,
        }

    def _pico_hid_query_device_id_iokit(self):
        selected = self.pico_device_combo.currentData()
        if not selected and self.pico_detected_devices:
            selected = self.pico_detected_devices[0]
        if not selected:
            raise RuntimeError("No Pico device selected. Click Detect first.")

        vid = self._usb_id_to_int(selected.get("vendor", ""), 0)
        pid = self._usb_id_to_int(selected.get("product", ""), 0)
        serial_hint = (selected.get("serial", "") or "").strip().lower()
        if serial_hint == "unknown":
            serial_hint = ""

        if not (vid and pid):
            hid_candidates = self._collect_hid_devices_macos() if sys.platform == "darwin" else []
            for cand in hid_candidates:
                name = (cand.get("name", "") or "").lower()
                manufacturer = (cand.get("manufacturer", "") or "").lower()
                if "pinscape" not in name and "pinscape" not in manufacturer:
                    continue
                cvid = self._usb_id_to_int(cand.get("vendor", ""), 0)
                cpid = self._usb_id_to_int(cand.get("product", ""), 0)
                if cvid and cpid:
                    vid = cvid
                    pid = cpid
                    cserial = (cand.get("serial", "") or "").strip().lower()
                    if cserial and cserial != "unknown":
                        serial_hint = cserial
                    break
            if not (vid and pid):
                raise RuntimeError("Selected Pico has invalid USB VID/PID.")

        iokit = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/IOKit.framework/IOKit")
        cf = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")

        k_cf_string_encoding_utf8 = 0x08000100
        k_cf_number_sint32_type = 3
        k_iohid_report_type_input = 0
        k_iohid_report_type_output = 1
        k_iohid_report_type_feature = 2
        report_id = 4

        cf.CFRelease.argtypes = [ctypes.c_void_p]
        cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
        cf.CFStringGetCString.restype = ctypes.c_bool
        cf.CFNumberGetValue.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        cf.CFNumberGetValue.restype = ctypes.c_bool
        cf.CFSetGetCount.argtypes = [ctypes.c_void_p]
        cf.CFSetGetCount.restype = ctypes.c_long
        cf.CFSetGetValues.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        cf.CFSetGetValues.restype = None

        iokit.IOHIDManagerCreate.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        iokit.IOHIDManagerCreate.restype = ctypes.c_void_p
        iokit.IOHIDManagerSetDeviceMatching.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        iokit.IOHIDManagerSetDeviceMatching.restype = None
        iokit.IOHIDManagerOpen.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        iokit.IOHIDManagerOpen.restype = ctypes.c_int
        iokit.IOHIDManagerCopyDevices.argtypes = [ctypes.c_void_p]
        iokit.IOHIDManagerCopyDevices.restype = ctypes.c_void_p
        iokit.IOHIDDeviceGetProperty.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        iokit.IOHIDDeviceGetProperty.restype = ctypes.c_void_p
        iokit.IOHIDDeviceOpen.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        iokit.IOHIDDeviceOpen.restype = ctypes.c_int
        iokit.IOHIDDeviceClose.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        iokit.IOHIDDeviceClose.restype = ctypes.c_int
        iokit.IOHIDDeviceSetReport.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint8),
            ctypes.c_long,
        ]
        iokit.IOHIDDeviceSetReport.restype = ctypes.c_int
        iokit.IOHIDDeviceGetReport.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint8),
            ctypes.POINTER(ctypes.c_long),
        ]
        iokit.IOHIDDeviceGetReport.restype = ctypes.c_int

        def _cf_key(name: str):
            return cf.CFStringCreateWithCString(None, name.encode("utf-8"), k_cf_string_encoding_utf8)

        def _get_int_property(device_ref, key_name: str):
            key = _cf_key(key_name)
            try:
                val = iokit.IOHIDDeviceGetProperty(device_ref, key)
            finally:
                if key:
                    cf.CFRelease(key)
            if not val:
                return None
            out = ctypes.c_int32(0)
            ok = cf.CFNumberGetValue(val, k_cf_number_sint32_type, ctypes.byref(out))
            if not ok:
                return None
            return int(out.value)

        def _get_str_property(device_ref, key_name: str):
            key = _cf_key(key_name)
            try:
                val = iokit.IOHIDDeviceGetProperty(device_ref, key)
            finally:
                if key:
                    cf.CFRelease(key)
            if not val:
                return ""
            buf = ctypes.create_string_buffer(256)
            ok = cf.CFStringGetCString(val, buf, len(buf), k_cf_string_encoding_utf8)
            if not ok:
                return ""
            return buf.value.decode("utf-8", errors="ignore")

        mgr = iokit.IOHIDManagerCreate(None, 0)
        if not mgr:
            raise RuntimeError("IOHIDManagerCreate failed.")
        devices_set = None
        selected_devs = []
        try:
            iokit.IOHIDManagerSetDeviceMatching(mgr, None)
            iokit.IOHIDManagerOpen(mgr, 0)
            devices_set = iokit.IOHIDManagerCopyDevices(mgr)
            if not devices_set:
                raise RuntimeError("IOHIDManagerCopyDevices failed.")

            count = cf.CFSetGetCount(devices_set)
            if count <= 0:
                raise RuntimeError("No HID devices found via IOHID.")
            values = (ctypes.c_void_p * count)()
            cf.CFSetGetValues(devices_set, values)

            for dev_ref in values:
                dvid = _get_int_property(dev_ref, "VendorID")
                dpid = _get_int_property(dev_ref, "ProductID")
                if dvid != vid or dpid != pid:
                    continue
                if self._is_pinscape_pico_device(selected):
                    d_usage_page = _get_int_property(dev_ref, "PrimaryUsagePage")
                    d_usage = _get_int_property(dev_ref, "PrimaryUsage")
                    if d_usage_page is not None and int(d_usage_page) == 6 and d_usage is not None and int(d_usage) == 0:
                        pass
                dserial = _get_str_property(dev_ref, "SerialNumber").strip().lower()
                if serial_hint and dserial and dserial != serial_hint:
                    continue
                selected_devs.append(dev_ref)

            if not selected_devs:
                raise RuntimeError(f"No matching HID device for VID:PID {vid:04x}:{pid:04x}.")

            payload63 = bytes([0x01])
            if len(payload63) < 63:
                payload63 += bytes(63 - len(payload63))
            attempts = []
            for rid_try in (report_id, 1, 2, 3, 4, 5, 0):
                attempts.extend(
                    [
                        (k_iohid_report_type_output, rid_try, payload63),
                        (k_iohid_report_type_output, 0, bytes([rid_try & 0xFF]) + payload63),
                        (k_iohid_report_type_output, rid_try, payload63 + bytes([0x00])),
                        (k_iohid_report_type_feature, rid_try, payload63),
                        (k_iohid_report_type_feature, 0, bytes([rid_try & 0xFF]) + payload63),
                        (k_iohid_report_type_feature, rid_try, payload63 + bytes([0x00])),
                    ]
                )

            read_rids = [report_id, 0, 1, 2, 3, 5]
            for dev_ref in selected_devs:
                open_res = iokit.IOHIDDeviceOpen(dev_ref, 0)
                if open_res != 0:
                    continue
                try:
                    for rtype, rid, payload in attempts:
                        arr = (ctypes.c_uint8 * len(payload))(*payload)
                        kr = iokit.IOHIDDeviceSetReport(
                            dev_ref,
                            int(rtype),
                            int(rid),
                            arr,
                            len(payload),
                        )
                        if kr != 0:
                            continue
                        time.sleep(0.04)
                        for _ in range(6):
                            for rrid in read_rids:
                                buf = (ctypes.c_uint8 * 64)()
                                length = ctypes.c_long(64)
                                kr_read = iokit.IOHIDDeviceGetReport(
                                    dev_ref,
                                    int(k_iohid_report_type_input),
                                    int(rrid),
                                    buf,
                                    ctypes.byref(length),
                                )
                                if kr_read == 0 and length.value > 0:
                                    data = bytes(buf[: length.value])
                                    parsed = self._parse_pico_device_id_report(data)
                                    if parsed:
                                        return parsed
                            time.sleep(0.04)
                finally:
                    with contextlib.suppress(Exception):
                        iokit.IOHIDDeviceClose(dev_ref, 0)

            raise RuntimeError("No device responded to QUERY DEVICE ID.")
        finally:
            if devices_set:
                with contextlib.suppress(Exception):
                    cf.CFRelease(devices_set)
            with contextlib.suppress(Exception):
                cf.CFRelease(mgr)

    def _parse_relaxed_json_like(self, raw: str):
        # Accept Pinscape-style config syntax: // comments, bare keys, trailing commas.
        txt = raw
        txt = re.sub(r"/\*.*?\*/", "", txt, flags=re.S)
        txt = re.sub(r"//.*?$", "", txt, flags=re.M)
        # Quote bare object keys: key: value -> "key": value
        txt = re.sub(r'(^|[{,]\s*)([A-Za-z_][A-Za-z0-9_]*)\s*:', r'\1"\2":', txt)
        # Convert hex integer literals (e.g. 0x1C) outside quoted strings to decimal.
        def _convert_hex_outside_strings(s: str):
            out = []
            i = 0
            in_str = False
            quote = ""
            while i < len(s):
                ch = s[i]
                if in_str:
                    out.append(ch)
                    if ch == "\\":
                        i += 1
                        if i < len(s):
                            out.append(s[i])
                    elif ch == quote:
                        in_str = False
                    i += 1
                    continue
                if ch in ("'", '"'):
                    in_str = True
                    quote = ch
                    out.append(ch)
                    i += 1
                    continue
                if ch == "0" and i + 2 < len(s) and s[i + 1] in ("x", "X"):
                    j = i + 2
                    while j < len(s) and s[j] in "0123456789abcdefABCDEF":
                        j += 1
                    if j > i + 2:
                        try:
                            out.append(str(int(s[i:j], 16)))
                            i = j
                            continue
                        except Exception:
                            pass
                out.append(ch)
                i += 1
            return "".join(out)
        txt = _convert_hex_outside_strings(txt)
        # Remove trailing commas before } or ]
        txt = re.sub(r",\s*([}\]])", r"\1", txt)
        return json.loads(txt)

    def _show_text_dialog(self, title: str, text: str, banner: str = ""):
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        dlg.resize(900, 620)
        lay = QVBoxLayout(dlg)
        if banner:
            head = QLabel(banner)
            head.setStyleSheet("color: #7dd3fc; font-weight: 700;")
            lay.addWidget(head)
        box = QTextEdit()
        box.setReadOnly(True)
        box.setPlainText(text)
        lay.addWidget(box, 1)
        btn_row = QHBoxLayout()
        btn_row.addWidget(self._make_copy_button(lambda: box.toPlainText(), title))
        btn_row.addStretch(1)
        btns = QDialogButtonBox(QDialogButtonBox.Close)
        btns.button(QDialogButtonBox.Close).clicked.connect(dlg.close)
        btn_row.addWidget(btns)
        lay.addLayout(btn_row)
        dlg.exec()

    def _show_pico_flash_success_popup(self):
        box = QMessageBox(self)
        box.setWindowTitle("Pico Config")
        box.setIcon(QMessageBox.Information)
        box.setText("Flashing successful")
        box.setStyleSheet("QLabel{color:#16a34a;font-weight:700;}")
        box.exec()

    def _show_pico_flash_failed_popup(self, message: str):
        box = QMessageBox(self)
        box.setWindowTitle("Pico Config")
        box.setIcon(QMessageBox.Warning)
        box.setText("Flashing failed")
        box.setInformativeText(message or "Unknown error.")
        box.setStyleSheet("QLabel{color:#dc2626;font-weight:700;}")
        box.exec()

    def _show_info_dialog(self, title: str, message: str):
        QMessageBox.information(self, title, message)

    def _show_pico_firmware_json(self):
        try:
            path, raw, data, parse_error = self._read_pico_firmware_json()
            if data is not None:
                pretty = json.dumps(data, indent=2, ensure_ascii=False)
            else:
                pretty = raw
            self.log_queue.put(f"Pico JSON loaded: {path}")
            if parse_error and data is None:
                self.log_queue.put(f"Note: file is not strict JSON ({parse_error}); showing raw text.")
            self.log_queue.put(pretty)
            self._show_text_dialog(f"Pico JSON: {path.name}", pretty)
        except Exception as e:
            QMessageBox.warning(self, "Show Pico JSON", f"Could not load JSON.\n\n{e}")

    def _extract_first_json_block(self, text: str):
        if not text:
            return ""
        decoder = json.JSONDecoder()
        for idx, ch in enumerate(text):
            if ch not in "{[":
                continue
            try:
                obj, end = decoder.raw_decode(text[idx:])
            except Exception:
                continue
            return json.dumps(obj, indent=2, ensure_ascii=False)
        return ""

    def _format_json_like_text(self, text: str, allow_fragment_extract: bool = False):
        raw = text or ""
        with contextlib.suppress(Exception):
            obj = json.loads(raw)
            return json.dumps(obj, indent=2, ensure_ascii=False)
        with contextlib.suppress(Exception):
            obj = self._parse_relaxed_json_like(raw)
            return json.dumps(obj, indent=2, ensure_ascii=False)
        if allow_fragment_extract:
            extracted = self._extract_first_json_block(raw)
            if extracted:
                return extracted
        return raw

    def _infer_json_filename_from_text(self, text: str):
        raw = text or ""
        # Prefer explicit mentions in comment lines, e.g.:
        # // VTConfig-VPX-10.8.X-DOF_v1.1.json
        for line in raw.splitlines()[:80]:
            m = re.search(r"([A-Za-z0-9._ ()+-]+\.json)\b", line, flags=re.I)
            if m:
                name = m.group(1).strip()
                if "/" not in name and "\\" not in name:
                    return name
        # Fallback: first filename-like token anywhere.
        m = re.search(r"([A-Za-z0-9._ ()+-]+\.json)\b", raw, flags=re.I)
        if m:
            name = m.group(1).strip()
            if "/" not in name and "\\" not in name:
                return name
        return ""

    def _try_read_pico_json_over_serial(self):
        if serial is None:
            raise RuntimeError("pyserial is missing in this runtime.")
        ser = None
        used_port = ""
        transcript_parts = []
        try:
            ser, used_port = self._open_selected_pico_serial()
            with contextlib.suppress(Exception):
                ser.reset_input_buffer()
                ser.reset_output_buffer()
            probe_cmds = [
                "GET_CONFIG_JSON\n",
                "GET_JSON\n",
                "GET_CONFIG\n",
                "CONFIG?\n",
                "DUMP_JSON\n",
            ]
            for cmd in probe_cmds:
                ser.write(cmd.encode("utf-8", errors="ignore"))
                ser.flush()
                time.sleep(0.15)
                chunk = ser.read(4096)
                if chunk:
                    decoded = chunk.decode("utf-8", errors="ignore")
                    transcript_parts.append(decoded)
                    maybe = self._extract_first_json_block(decoded)
                    if maybe:
                        return used_port, maybe, "".join(transcript_parts)
            # Keep reading briefly in case device responds asynchronously.
            end = time.time() + 1.8
            while time.time() < end:
                chunk = ser.read(4096)
                if chunk:
                    decoded = chunk.decode("utf-8", errors="ignore")
                    transcript_parts.append(decoded)
                time.sleep(0.05)
            full = "".join(transcript_parts)
            maybe = self._extract_first_json_block(full)
            if maybe:
                return used_port, maybe, full
            raise RuntimeError("Device did not return readable JSON.")
        finally:
            if ser is not None:
                with contextlib.suppress(Exception):
                    ser.close()

    def _fetch_pico_config_text_from_device(self):
        protocol = self.pico_protocol.currentText().strip()
        selected = self.pico_device_combo.currentData()
        tried_vendor = False
        vendor_err = None
        prefer_vendor = protocol.startswith("Pinscape HID")
        if selected and self._is_pinscape_pico_device(selected):
            prefer_vendor = True
        if prefer_vendor:
            tried_vendor = True
            try:
                txt = self._pico_vendor_get_config(file_id=0x00)
                inferred_name = ""
                with contextlib.suppress(Exception):
                    inferred_name = self._infer_json_filename_from_text(txt)
                return txt, "vendor", inferred_name
            except Exception as e:
                vendor_err = e

        try:
            used_port, serial_json, _transcript = self._try_read_pico_json_over_serial()
            inferred_name = ""
            with contextlib.suppress(Exception):
                inferred_name = self._infer_json_filename_from_text(serial_json)
            return serial_json, f"serial:{used_port}", inferred_name
        except Exception as serial_err:
            if vendor_err is not None:
                raise RuntimeError(f"Vendor read failed: {vendor_err}\nSerial read failed: {serial_err}")
            if tried_vendor:
                raise RuntimeError(f"Pinscape read failed: {serial_err}")
            raise

    def _json_object_from_text(self, raw_text: str):
        raw = raw_text or ""
        with contextlib.suppress(Exception):
            obj = json.loads(raw)
            if isinstance(obj, dict):
                return obj
        with contextlib.suppress(Exception):
            obj = self._parse_relaxed_json_like(raw)
            if isinstance(obj, dict):
                return obj
        extracted = self._extract_first_json_block(raw)
        if extracted:
            with contextlib.suppress(Exception):
                obj = json.loads(extracted)
                if isinstance(obj, dict):
                    return obj
        return None

    def _ensure_pico_json_for_mapping(self):
        current_path = (self.pico_fw_json_path.text() or "").strip()
        if current_path:
            p = Path(current_path)
            if p.exists() and p.is_file():
                return p

        txt, source_kind, inferred_name = self._fetch_pico_config_text_from_device()
        obj = self._json_object_from_text(txt)
        if not isinstance(obj, dict):
            raise RuntimeError("Device returned config data, but it is not a JSON object.")

        name = (inferred_name or "").strip()
        if not name.lower().endswith(".json"):
            name = f"pico-device-config-{int(time.time())}.json"
        safe_name = re.sub(r"[^A-Za-z0-9._ ()+-]", "_", name)
        out_path = Path("/tmp") / safe_name
        out_path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        self.pico_fw_json_path.setText(str(out_path))
        self.log_queue.put(f"Pico mapping JSON loaded from {source_kind} and saved to {out_path}")
        return out_path

    def _read_pico_device_json(self):
        self.active_flash_target = "pico"
        if hasattr(self, "pico_log"):
            self.pico_log.clear()

        def task():
            self.log_queue.put("=== Pico Read Device JSON ===")
            try:
                txt, source_kind, inferred_name = self._fetch_pico_config_text_from_device()
                pretty_json = self._format_json_like_text(txt, allow_fragment_extract=True)
                self.log_queue.put(f"Read JSON from {source_kind}")
                self.log_queue.put(pretty_json)
                if inferred_name:
                    self.log_queue.put(f"{UI_PICO_TITLE_PREFIX}{inferred_name}")
                else:
                    self.log_queue.put(f"{UI_PICO_TITLE_PREFIX}Device JSON ({source_kind})")
                banner = inferred_name or f"Device JSON ({source_kind})"
                title = "Pico Device Config (Vendor)" if source_kind == "vendor" else f"Pico Device JSON ({source_kind})"
                self.log_queue.put((UI_SHOW_TEXT_DIALOG, title, pretty_json, banner))
            except Exception as e:
                msg = (
                    f"Could not read JSON from device.\n\n{e}\n\n"
                    "Notes:\n"
                    "- Many Pinscape/VirtuaTilt builds do not expose full JSON config over USB.\n"
                    "- In that case, use your local JSON file with 'Show Config' / 'Send Config'."
                )
                self.log_queue.put(str(msg))
                self.log_queue.put((UI_SHOW_INFO_DIALOG, "Read Device JSON", msg))

        self._run_async(task)

    def _open_selected_pico_serial(self):
        if serial is None:
            raise RuntimeError("pyserial is missing in this runtime.")
        selected = self.pico_device_combo.currentData()
        if not selected and self.pico_detected_devices:
            selected = self.pico_detected_devices[0]
        port = ""
        if selected:
            port = (selected.get("serial_port", "") or "").strip()
        if not port:
            ports = serial_ports()
            if not ports:
                raise RuntimeError("No serial ports detected.")
            port = self._best_serial_port(ports)
        baud = int(self.pico_baud.value())
        return serial.Serial(port=port, baudrate=baud, timeout=0.2, write_timeout=0.5), port

    def _normalize_hid_byte(self, val):
        n = int(val)
        if n < 0 or n > 255:
            raise ValueError(f"HID byte out of range: {n}")
        return n

    def _try_send_pico_hid_report_iokit(self, command_bytes: bytes):
        selected = self.pico_device_combo.currentData()
        if not selected and self.pico_detected_devices:
            selected = self.pico_detected_devices[0]
        if not selected:
            raise RuntimeError("No Pico device selected. Click Detect first.")

        vid = self._usb_id_to_int(selected.get("vendor", ""), 0)
        pid = self._usb_id_to_int(selected.get("product", ""), 0)
        serial_hint = (selected.get("serial", "") or "").strip().lower()
        if serial_hint == "unknown":
            serial_hint = ""

        if not (vid and pid):
            # Manual serial entries may not carry VID/PID. Auto-resolve from connected HID devices.
            hid_candidates = self._collect_hid_devices_macos() if sys.platform == "darwin" else []
            for cand in hid_candidates:
                name = (cand.get("name", "") or "").lower()
                manufacturer = (cand.get("manufacturer", "") or "").lower()
                if "pinscape" not in name and "pinscape" not in manufacturer:
                    continue
                cvid = self._usb_id_to_int(cand.get("vendor", ""), 0)
                cpid = self._usb_id_to_int(cand.get("product", ""), 0)
                if cvid and cpid:
                    vid = cvid
                    pid = cpid
                    cserial = (cand.get("serial", "") or "").strip().lower()
                    if cserial and cserial != "unknown":
                        serial_hint = cserial
                    self.log_queue.put(f"Pico HID auto-resolved VID:PID to {vid:04x}:{pid:04x}")
                    break
            if not (vid and pid):
                raise RuntimeError("Selected Pico has invalid USB VID/PID.")

        iokit = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/IOKit.framework/IOKit")
        cf = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")

        k_cf_string_encoding_utf8 = 0x08000100
        k_cf_number_sint32_type = 3
        k_iohid_report_type_output = 1
        k_iohid_report_type_feature = 2
        report_id = 4  # Pinscape feedback controller HID interface

        cf.CFRelease.argtypes = [ctypes.c_void_p]
        cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
        cf.CFStringGetCString.restype = ctypes.c_bool
        cf.CFNumberGetValue.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        cf.CFNumberGetValue.restype = ctypes.c_bool
        cf.CFSetGetCount.argtypes = [ctypes.c_void_p]
        cf.CFSetGetCount.restype = ctypes.c_long
        cf.CFSetGetValues.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        cf.CFSetGetValues.restype = None

        iokit.IOHIDManagerCreate.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        iokit.IOHIDManagerCreate.restype = ctypes.c_void_p
        iokit.IOHIDManagerSetDeviceMatching.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        iokit.IOHIDManagerSetDeviceMatching.restype = None
        iokit.IOHIDManagerOpen.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        iokit.IOHIDManagerOpen.restype = ctypes.c_int
        iokit.IOHIDManagerCopyDevices.argtypes = [ctypes.c_void_p]
        iokit.IOHIDManagerCopyDevices.restype = ctypes.c_void_p
        iokit.IOHIDDeviceGetProperty.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        iokit.IOHIDDeviceGetProperty.restype = ctypes.c_void_p
        iokit.IOHIDDeviceOpen.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        iokit.IOHIDDeviceOpen.restype = ctypes.c_int
        iokit.IOHIDDeviceClose.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        iokit.IOHIDDeviceClose.restype = ctypes.c_int
        iokit.IOHIDDeviceSetReport.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint8),
            ctypes.c_long,
        ]
        iokit.IOHIDDeviceSetReport.restype = ctypes.c_int

        def _cf_key(name: str):
            return cf.CFStringCreateWithCString(None, name.encode("utf-8"), k_cf_string_encoding_utf8)

        def _get_int_property(device_ref, key_name: str):
            key = _cf_key(key_name)
            try:
                val = iokit.IOHIDDeviceGetProperty(device_ref, key)
            finally:
                if key:
                    cf.CFRelease(key)
            if not val:
                return None
            out = ctypes.c_int32(0)
            ok = cf.CFNumberGetValue(val, k_cf_number_sint32_type, ctypes.byref(out))
            if not ok:
                return None
            return int(out.value)

        def _get_str_property(device_ref, key_name: str):
            key = _cf_key(key_name)
            try:
                val = iokit.IOHIDDeviceGetProperty(device_ref, key)
            finally:
                if key:
                    cf.CFRelease(key)
            if not val:
                return ""
            buf = ctypes.create_string_buffer(256)
            ok = cf.CFStringGetCString(val, buf, len(buf), k_cf_string_encoding_utf8)
            if not ok:
                return ""
            return buf.value.decode("utf-8", errors="ignore")

        mgr = iokit.IOHIDManagerCreate(None, 0)
        if not mgr:
            raise RuntimeError("IOHIDManagerCreate failed.")
        devices_set = None
        selected_devs = []
        try:
            iokit.IOHIDManagerSetDeviceMatching(mgr, None)
            iokit.IOHIDManagerOpen(mgr, 0)
            devices_set = iokit.IOHIDManagerCopyDevices(mgr)
            if not devices_set:
                raise RuntimeError("IOHIDManagerCopyDevices failed.")

            count = cf.CFSetGetCount(devices_set)
            if count <= 0:
                raise RuntimeError("No HID devices found via IOHID.")
            values = (ctypes.c_void_p * count)()
            cf.CFSetGetValues(devices_set, values)

            for dev_ref in values:
                dvid = _get_int_property(dev_ref, "VendorID")
                dpid = _get_int_property(dev_ref, "ProductID")
                if dvid != vid or dpid != pid:
                    continue
                # Pinscape exposes multiple HID interfaces; prefer the feedback one.
                if self._is_pinscape_pico_device(selected):
                    d_usage_page = _get_int_property(dev_ref, "PrimaryUsagePage")
                    d_usage = _get_int_property(dev_ref, "PrimaryUsage")
                    if d_usage_page is not None and int(d_usage_page) == 6 and d_usage is not None and int(d_usage) == 0:
                        pass
                dserial = _get_str_property(dev_ref, "SerialNumber").strip().lower()
                if serial_hint and dserial and dserial != serial_hint:
                    continue
                selected_devs.append(dev_ref)

            if not selected_devs:
                raise RuntimeError(f"No matching HID device for VID:PID {vid:04x}:{pid:04x}.")

            # Try multiple framing variants since some stacks expect report ID in-band.
            payload63 = bytes(command_bytes[:63])
            if len(payload63) < 63:
                payload63 += bytes(63 - len(payload63))
            attempts = []
            for rid_try in (report_id, 1, 2, 3, 4, 5, 0):
                attempts.extend(
                    [
                        (k_iohid_report_type_output, rid_try, payload63),
                        (k_iohid_report_type_output, 0, bytes([rid_try & 0xFF]) + payload63),
                        (k_iohid_report_type_output, rid_try, payload63 + bytes([0x00])),
                        (k_iohid_report_type_feature, rid_try, payload63),
                        (k_iohid_report_type_feature, 0, bytes([rid_try & 0xFF]) + payload63),
                        (k_iohid_report_type_feature, rid_try, payload63 + bytes([0x00])),
                    ]
                )

            last_err = None
            for dev_ref in selected_devs:
                open_res = iokit.IOHIDDeviceOpen(dev_ref, 0)
                if open_res != 0:
                    last_err = open_res
                    continue
                try:
                    for rtype, rid, payload in attempts:
                        arr = (ctypes.c_uint8 * len(payload))(*payload)
                        kr = iokit.IOHIDDeviceSetReport(
                            dev_ref,
                            int(rtype),
                            int(rid),
                            arr,
                            len(payload),
                        )
                        if kr == 0:
                            self.log_queue.put(f"Pico HID write ok: type={rtype} id={rid} len={len(payload)}")
                            return
                        last_err = kr
                finally:
                    with contextlib.suppress(Exception):
                        iokit.IOHIDDeviceClose(dev_ref, 0)

            raise RuntimeError(f"IOHIDDeviceSetReport failed ({last_err}).")
        finally:
            if devices_set:
                with contextlib.suppress(Exception):
                    cf.CFRelease(devices_set)
            with contextlib.suppress(Exception):
                cf.CFRelease(mgr)

    def _pico_hid_apply_ports(self, mapping):
        if isinstance(mapping, dict):
            items = list(mapping.items())
        elif isinstance(mapping, list):
            items = []
            for row in mapping:
                if not isinstance(row, dict):
                    continue
                items.append((row.get("port"), row.get("value")))
        else:
            raise RuntimeError("ports must be an object or list.")
        for port_raw, value_raw in items:
            if port_raw is None:
                continue
            port = max(1, min(255, int(port_raw)))
            value = max(0, min(255, int(value_raw if value_raw is not None else 0)))
            self._try_send_pico_hid_report_iokit(bytes([0x22, 0x01, port, value]))
            time.sleep(0.003)

    def _pinscape_status_text(self, code: int):
        name = PINSCAPE_VENDOR_STATUS.get(int(code), "UNKNOWN")
        return f"{name} ({int(code)})"

    def _next_pico_vendor_token(self):
        tok = int(self._pico_vendor_token) & 0xFFFFFFFF
        self._pico_vendor_token = ((tok + 1) & 0xFFFFFFFF) or 1
        return tok

    def _open_selected_pico_vendor_usb(self):
        _ensure_pyusb_loaded()
        if usb_core is None or usb_util is None:
            raise RuntimeError("PyUSB backend is unavailable in this runtime.")

        selected = self.pico_device_combo.currentData()
        if not selected and self.pico_detected_devices:
            selected = self.pico_detected_devices[0]
        if not selected:
            raise RuntimeError("No Pico device selected. Click Detect first.")

        vid = self._usb_id_to_int(selected.get("vendor", ""), 0)
        pid = self._usb_id_to_int(selected.get("product", ""), 0)
        if vid <= 0 or pid <= 0:
            # Manual/partial entries can miss VID/PID; try to resolve from detected Pinscape rows.
            for cand in self.pico_detected_devices:
                if not self._is_pinscape_pico_device(cand):
                    continue
                cvid = self._usb_id_to_int(cand.get("vendor", ""), 0)
                cpid = self._usb_id_to_int(cand.get("product", ""), 0)
                if cvid > 0 and cpid > 0:
                    vid, pid = cvid, cpid
                    cserial = (cand.get("serial", "") or "").strip().lower()
                    if cserial and cserial != "unknown":
                        selected = cand
                    break
        if vid <= 0 or pid <= 0:
            raise RuntimeError("Selected Pico has invalid USB VID/PID.")

        serial_hint = (selected.get("serial", "") or "").strip().lower()
        if serial_hint == "unknown":
            serial_hint = ""

        devices = list(usb_core.find(find_all=True, idVendor=vid, idProduct=pid) or [])
        if not devices:
            raise RuntimeError(f"USB open failed for VID:PID {vid:04x}:{pid:04x}.")

        dev = devices[0]
        if serial_hint:
            for cand in devices:
                with contextlib.suppress(Exception):
                    if (cand.serial_number or "").strip().lower() == serial_hint:
                        dev = cand
                        break

        with contextlib.suppress(Exception):
            dev.set_configuration()
        cfg = dev.get_active_configuration()
        selected_intf = None
        ep_out = None
        ep_in = None

        # Preferred: vendor-specific interface with bulk IN/OUT endpoints.
        for intf in cfg:
            if int(intf.bInterfaceClass) != 0xFF:
                continue
            cand_out = None
            cand_in = None
            for ep in intf:
                eptype = usb_util.endpoint_type(ep.bmAttributes)
                if eptype != usb_util.ENDPOINT_TYPE_BULK:
                    continue
                edir = usb_util.endpoint_direction(ep.bEndpointAddress)
                if edir == usb_util.ENDPOINT_OUT and cand_out is None:
                    cand_out = ep
                elif edir == usb_util.ENDPOINT_IN and cand_in is None:
                    cand_in = ep
            if cand_out is not None and cand_in is not None:
                selected_intf = intf
                ep_out = cand_out
                ep_in = cand_in
                break

        # Fallback: first interface exposing both bulk endpoints.
        if selected_intf is None:
            for intf in cfg:
                cand_out = None
                cand_in = None
                for ep in intf:
                    eptype = usb_util.endpoint_type(ep.bmAttributes)
                    if eptype != usb_util.ENDPOINT_TYPE_BULK:
                        continue
                    edir = usb_util.endpoint_direction(ep.bEndpointAddress)
                    if edir == usb_util.ENDPOINT_OUT and cand_out is None:
                        cand_out = ep
                    elif edir == usb_util.ENDPOINT_IN and cand_in is None:
                        cand_in = ep
                if cand_out is not None and cand_in is not None:
                    selected_intf = intf
                    ep_out = cand_out
                    ep_in = cand_in
                    break

        if selected_intf is None or ep_out is None or ep_in is None:
            with contextlib.suppress(Exception):
                usb_util.dispose_resources(dev)
            raise RuntimeError("No Pinscape vendor bulk interface found on selected device.")

        intf_num = int(selected_intf.bInterfaceNumber)
        with contextlib.suppress(Exception):
            if dev.is_kernel_driver_active(intf_num):
                dev.detach_kernel_driver(intf_num)
        usb_util.claim_interface(dev, intf_num)
        return dev, intf_num, ep_out.bEndpointAddress, ep_in.bEndpointAddress

    def _pico_vendor_read_exact(self, dev, ep_in_addr: int, nbytes: int, timeout_ms: int):
        data = bytearray()
        remain = int(nbytes)
        while remain > 0:
            chunk = dev.read(ep_in_addr, remain, timeout=timeout_ms)
            if chunk is None:
                break
            b = bytes(chunk)
            if not b:
                break
            data.extend(b)
            remain -= len(b)
        if len(data) != nbytes:
            raise RuntimeError(f"Incomplete vendor read: expected {nbytes}, got {len(data)} bytes.")
        return bytes(data)

    def _pico_vendor_send_request(self, dev, ep_out_addr: int, ep_in_addr: int, cmd: int, args: bytes, xfer_out: bytes):
        args = bytes(args or b"")
        xfer_out = bytes(xfer_out or b"")
        if len(args) > 16:
            raise RuntimeError(f"Vendor request args too large: {len(args)} > 16.")
        if len(xfer_out) > 0xFFFF:
            raise RuntimeError(f"Vendor request payload too large: {len(xfer_out)} > 65535.")

        token = self._next_pico_vendor_token()
        args16 = args + bytes(16 - len(args))
        xfer_len = len(xfer_out) & 0xFFFF
        checksum = (~((token + (cmd & 0xFF) + xfer_len) & 0xFFFFFFFF)) & 0xFFFFFFFF
        req = struct.pack("<IIBBH16s", token, checksum, cmd & 0xFF, len(args), xfer_len, args16)

        # Clear stale replies from previous interrupted exchanges.
        with contextlib.suppress(Exception):
            while True:
                dev.read(ep_in_addr, 512, timeout=5)

        written = dev.write(ep_out_addr, req, timeout=1000)
        if int(written) != len(req):
            raise RuntimeError(f"Vendor request write short: wrote {written}/{len(req)} bytes.")
        if xfer_out:
            written2 = dev.write(ep_out_addr, xfer_out, timeout=2000)
            if int(written2) != len(xfer_out):
                raise RuntimeError(f"Vendor transfer write short: wrote {written2}/{len(xfer_out)} bytes.")

        for _ in range(12):
            resp_raw = self._pico_vendor_read_exact(dev, ep_in_addr, 28, 1200)
            resp_token, resp_cmd, _args_size, status, xfer_bytes, _reserved, _args16 = struct.unpack(
                "<IBBHHH16s", resp_raw
            )
            if int(resp_token) != token:
                if xfer_bytes:
                    _ = self._pico_vendor_read_exact(dev, ep_in_addr, int(xfer_bytes), 1200)
                continue
            if int(resp_cmd) != (cmd & 0xFF):
                raise RuntimeError(
                    f"Vendor reply mismatch: cmd=0x{resp_cmd:02x}, expected 0x{cmd & 0xFF:02x}."
                )
            xfer_in = b""
            if xfer_bytes:
                xfer_in = self._pico_vendor_read_exact(dev, ep_in_addr, int(xfer_bytes), 2000)
            return int(status), xfer_in

        raise RuntimeError("Vendor reply mismatch: no matching reply token.")

    def _pico_vendor_put_config(self, raw_text: str, file_id: int = 0x00):
        payload = (raw_text or "").encode("utf-8", errors="ignore")
        page_size = 4096
        n_pages = (len(payload) + page_size - 1) // page_size
        crc = zlib.crc32(payload) & 0xFFFFFFFF
        subcmd_put = 0x02
        cmd_config = 0x06
        status_retry_ok = 17

        dev = None
        intf_num = None
        try:
            dev, intf_num, ep_out, ep_in = self._open_selected_pico_vendor_usb()

            # Start-of-file marker.
            start_args = struct.pack("<BBHHHI", subcmd_put, file_id & 0xFF, 0xFFFF, n_pages, 0, crc)
            stat, _ = self._pico_vendor_send_request(dev, ep_out, ep_in, cmd_config, start_args, b"")
            if stat != 0:
                raise RuntimeError(f"Vendor config start failed: {self._pinscape_status_text(stat)}.")

            # Transfer data pages.
            for page_no in range(n_pages):
                start = page_no * page_size
                chunk = payload[start : start + page_size]
                args = struct.pack("<BBHHHI", subcmd_put, file_id & 0xFF, page_no, n_pages, 0, crc)
                accepted = False
                for attempt in range(4):
                    stat, _ = self._pico_vendor_send_request(dev, ep_out, ep_in, cmd_config, args, chunk)
                    if stat == 0:
                        accepted = True
                        break
                    if stat == status_retry_ok and attempt > 0:
                        accepted = True
                        break
                    if attempt >= 3:
                        raise RuntimeError(
                            f"Vendor config page {page_no + 1}/{n_pages} failed: "
                            f"{self._pinscape_status_text(stat)}."
                        )
                if not accepted:
                    raise RuntimeError(f"Vendor config page {page_no + 1}/{n_pages} not accepted.")
        finally:
            if dev is not None and usb_util is not None:
                with contextlib.suppress(Exception):
                    if intf_num is not None:
                        usb_util.release_interface(dev, intf_num)
                with contextlib.suppress(Exception):
                    usb_util.dispose_resources(dev)

    def _pico_vendor_get_config(self, file_id: int = 0x00):
        cmd_config = 0x06
        subcmd_get = 0x01
        status_ok = 0
        status_eof = 13
        status_not_found = 16

        dev = None
        intf_num = None
        chunks = []
        try:
            dev, intf_num, ep_out, ep_in = self._open_selected_pico_vendor_usb()
            page_no = 0
            while True:
                args = struct.pack("<BBHHHI", subcmd_get, file_id & 0xFF, page_no, 0, 0, 0)
                stat, xfer_in = self._pico_vendor_send_request(dev, ep_out, ep_in, cmd_config, args, b"")
                if stat == status_ok:
                    if xfer_in:
                        chunks.append(bytes(xfer_in))
                    page_no += 1
                    continue
                if stat == status_eof:
                    break
                if stat == status_not_found:
                    raise RuntimeError("No config file found on device.")
                raise RuntimeError(f"Vendor get-config failed: {self._pinscape_status_text(stat)}.")
        finally:
            if dev is not None and usb_util is not None:
                with contextlib.suppress(Exception):
                    if intf_num is not None:
                        usb_util.release_interface(dev, intf_num)
                with contextlib.suppress(Exception):
                    usb_util.dispose_resources(dev)

        if not chunks:
            raise RuntimeError("Device returned no config data.")
        merged = b"".join(chunks)
        return merged.decode("utf-8", errors="replace")

    def _pico_vendor_set_output_test_mode(self, enable: bool, timeout_ms: int = 0):
        cmd_outputs = 0x11
        subcmd_test_mode = 0x02
        args = struct.pack("<BBHI", subcmd_test_mode, 1 if enable else 0, 0, int(timeout_ms) & 0xFFFFFFFF)
        dev = None
        intf_num = None
        try:
            dev, intf_num, ep_out, ep_in = self._open_selected_pico_vendor_usb()
            stat, _ = self._pico_vendor_send_request(dev, ep_out, ep_in, cmd_outputs, args, b"")
            if stat != 0:
                raise RuntimeError(f"Vendor output test mode failed: {self._pinscape_status_text(stat)}.")
        finally:
            if dev is not None and usb_util is not None:
                with contextlib.suppress(Exception):
                    if intf_num is not None:
                        usb_util.release_interface(dev, intf_num)
                with contextlib.suppress(Exception):
                    usb_util.dispose_resources(dev)

    def _pico_vendor_set_logical_output_port(self, port: int, level: int):
        cmd_outputs = 0x11
        subcmd_set_port = 0x01
        p = max(1, min(255, int(port)))
        v = max(0, min(255, int(level)))
        dev = None
        intf_num = None
        try:
            dev, intf_num, ep_out, ep_in = self._open_selected_pico_vendor_usb()
            attempts = [(p, v)]
            if p > 1:
                # Firmware variants sometimes index from zero.
                attempts.append((p - 1, v))
            last = None
            for pp, vv in attempts:
                args = bytes([subcmd_set_port, pp & 0xFF, vv & 0xFF])
                stat, _ = self._pico_vendor_send_request(dev, ep_out, ep_in, cmd_outputs, args, b"")
                if stat == 0:
                    return pp
                last = stat
            raise RuntimeError(f"Vendor set-port failed: {self._pinscape_status_text(last if last is not None else 1)}.")
        finally:
            if dev is not None and usb_util is not None:
                with contextlib.suppress(Exception):
                    if intf_num is not None:
                        usb_util.release_interface(dev, intf_num)
                with contextlib.suppress(Exception):
                    usb_util.dispose_resources(dev)

    def _pico_vendor_query_button_descs(self):
        cmd_buttons = 0x10
        subcmd_query_descs = 0x81
        dev = None
        intf_num = None
        try:
            dev, intf_num, ep_out, ep_in = self._open_selected_pico_vendor_usb()
            stat, xfer_in = self._pico_vendor_send_request(dev, ep_out, ep_in, cmd_buttons, bytes([subcmd_query_descs]), b"")
            if stat != 0:
                raise RuntimeError(f"Vendor button desc query failed: {self._pinscape_status_text(stat)}.")
        finally:
            if dev is not None and usb_util is not None:
                with contextlib.suppress(Exception):
                    if intf_num is not None:
                        usb_util.release_interface(dev, intf_num)
                with contextlib.suppress(Exception):
                    usb_util.dispose_resources(dev)

        if len(xfer_in) < 16:
            raise RuntimeError("Vendor button desc reply too short.")
        cb, ofs_desc, cb_desc, num_desc, _ofs_dev, _cb_dev, _num_dev, _r0 = struct.unpack("<HHHHHHHH", xfer_in[:16])
        if cb_desc <= 0:
            raise RuntimeError("Vendor button desc size is invalid.")
        descs = []
        for i in range(int(num_desc)):
            off = int(ofs_desc) + i * int(cb_desc)
            end = off + int(cb_desc)
            if end > len(xfer_in):
                break
            row = xfer_in[off:end]
            if len(row) < 8:
                continue
            descs.append(
                {
                    "index": i + 1,
                    "type": int(row[0]),
                    "source_type": int(row[1]),
                    "source_unit": int(row[2]),
                    "source_port": int(row[3]),
                    "source_active_high": int(row[4]),
                    "action_type": int(row[5]),
                    "action_detail": int(row[6]),
                    "flags": int(row[7]),
                }
            )
        return descs

    def _pico_vendor_query_button_states(self):
        cmd_buttons = 0x10
        subcmd_query_states = 0x82
        dev = None
        intf_num = None
        try:
            dev, intf_num, ep_out, ep_in = self._open_selected_pico_vendor_usb()
            stat, xfer_in = self._pico_vendor_send_request(dev, ep_out, ep_in, cmd_buttons, bytes([subcmd_query_states]), b"")
            if stat != 0:
                raise RuntimeError(f"Vendor button state query failed: {self._pinscape_status_text(stat)}.")
            return [1 if b else 0 for b in xfer_in]
        finally:
            if dev is not None and usb_util is not None:
                with contextlib.suppress(Exception):
                    if intf_num is not None:
                        usb_util.release_interface(dev, intf_num)
                with contextlib.suppress(Exception):
                    usb_util.dispose_resources(dev)

    def _pico_vendor_query_plunger_reading(self):
        cmd_plunger = 0x0F
        subcmd_query_reading = 0x81
        dev = None
        intf_num = None
        try:
            dev, intf_num, ep_out, ep_in = self._open_selected_pico_vendor_usb()
            stat, xfer_in = self._pico_vendor_send_request(dev, ep_out, ep_in, cmd_plunger, bytes([subcmd_query_reading]), b"")
            if stat != 0:
                raise RuntimeError(f"Vendor plunger query failed: {self._pinscape_status_text(stat)}.")
        finally:
            if dev is not None and usb_util is not None:
                with contextlib.suppress(Exception):
                    if intf_num is not None:
                        usb_util.release_interface(dev, intf_num)
                with contextlib.suppress(Exception):
                    usb_util.dispose_resources(dev)

        # PlungerReading minimum prefix needed for z/z0 fields:
        # cb(2), flags(2), rawPos(4), timestamp(8), z(2), z0(2) => 20 bytes
        if len(xfer_in) < 20:
            raise RuntimeError("Vendor plunger reading reply too short.")
        cb = struct.unpack_from("<H", xfer_in, 0)[0]
        if cb < 20 or cb > len(xfer_in):
            cb = min(len(xfer_in), 20)
        flags = struct.unpack_from("<H", xfer_in, 2)[0]
        raw_pos = struct.unpack_from("<I", xfer_in, 4)[0]
        z = struct.unpack_from("<h", xfer_in, 16)[0]
        z0 = struct.unpack_from("<h", xfer_in, 18)[0]
        return {
            "flags": int(flags),
            "raw_pos": int(raw_pos),
            "z": int(z),
            "z0": int(z0),
        }

    def _pico_vendor_set_plunger_calibration(self, cal_min: int, cal_zero: int, cal_max: int):
        cmd_plunger = 0x0F
        subcmd_set_cal = 0x07
        subcmd_commit = 0x40
        flag_calibrated = 0x0001
        cmin = max(0, min(0xFFFFFFFF, int(cal_min)))
        czero = max(0, min(0xFFFFFFFF, int(cal_zero)))
        cmax = max(0, min(0xFFFFFFFF, int(cal_max)))
        payload = struct.pack(
            "<HHIIII8I",
            52,  # sizeof(PlungerCal)
            flag_calibrated,
            cmin,
            czero,
            cmax,
            0,   # firingTimeMeasured
            0, 0, 0, 0, 0, 0, 0, 0,  # sensorData[8]
        )
        dev = None
        intf_num = None
        try:
            dev, intf_num, ep_out, ep_in = self._open_selected_pico_vendor_usb()
            stat, _ = self._pico_vendor_send_request(dev, ep_out, ep_in, cmd_plunger, bytes([subcmd_set_cal]), payload)
            if stat != 0:
                raise RuntimeError(f"Set plunger cal failed: {self._pinscape_status_text(stat)}.")
            stat2, _ = self._pico_vendor_send_request(dev, ep_out, ep_in, cmd_plunger, bytes([subcmd_commit]), b"")
            if stat2 != 0:
                raise RuntimeError(f"Commit plunger cal failed: {self._pinscape_status_text(stat2)}.")
        finally:
            if dev is not None and usb_util is not None:
                with contextlib.suppress(Exception):
                    if intf_num is not None:
                        usb_util.release_interface(dev, intf_num)
                with contextlib.suppress(Exception):
                    usb_util.dispose_resources(dev)

    def _start_pico_plunger_calibration(self):
        if not self.pico_input_descs:
            with contextlib.suppress(Exception):
                self._load_pico_input_tester()
        self._start_pico_input_test(show_popup=False)
        self.pico_plunger_calibrating = True
        # Calibrate against raw pull range, not previously calibrated scaling.
        self.pico_plunger_has_cal = False
        self.pico_plunger_cal_min = 0x7FFFFFFF
        self.pico_plunger_cal_max = 0
        self.pico_plunger_live_initialized = False
        self.pico_plunger_query_available = True
        self.pico_plunger_last_error = ""
        try:
            pl = self._pico_vendor_query_plunger_reading()
            sample = self._plunger_sample_value(pl)
            pct = self._plunger_percent_from_sample(sample)
            if hasattr(self, "pico_plunger_bar"):
                self.pico_plunger_bar.setValue(pct)
            if hasattr(self, "pico_plunger_value"):
                self.pico_plunger_value.setText(f"{pct}%")
        except Exception as e:
            self.pico_plunger_query_available = False
            self.pico_plunger_last_error = str(e)
            self.log_queue.put(f"Pico plunger read unavailable: {e}")
            if hasattr(self, "pico_plunger_cal_status"):
                self.pico_plunger_cal_status.setText("Plunger read unavailable")
                self.pico_plunger_cal_status.setStyleSheet("color:#f87171;font-weight:700;")
            QMessageBox.warning(
                self,
                "Pico Plunger Calibration",
                f"Plunger telemetry is unavailable.\n\n{e}\n\n"
                "Check that this firmware exposes plunger data over the Pinscape vendor interface.",
            )
            return
        if hasattr(self, "pico_plunger_cal_status"):
            self.pico_plunger_cal_status.setText("Calibrating ($): pull and release twice, then Apply Calibration")
            self.pico_plunger_cal_status.setStyleSheet("color:#fbbf24;font-weight:700;")
        if hasattr(self, "pico_plunger_help_label"):
            self.pico_plunger_help_label.setText("Pull and release the plunger twice, then click Apply Calibration.")
            self.pico_plunger_help_label.setStyleSheet("color:#fbbf24;font-weight:700;")
        self.log_queue.put(
            "Pico plunger calibration started. Pull and release plunger twice, then click Apply Calibration."
        )

    def _apply_pico_plunger_calibration(self):
        self.pico_plunger_calibrating = False
        span = int(self.pico_plunger_cal_max) - int(self.pico_plunger_cal_min)
        if span < 500:
            self.pico_plunger_has_cal = False
            if hasattr(self, "pico_plunger_cal_status"):
                self.pico_plunger_cal_status.setText("Calibration too small; retry")
                self.pico_plunger_cal_status.setStyleSheet("color:#f87171;font-weight:700;")
            if hasattr(self, "pico_plunger_help_label"):
                self.pico_plunger_help_label.setText(
                    "Calibration range was too small. Pull and release twice, then click Apply Calibration again."
                )
                self.pico_plunger_help_label.setStyleSheet("color:#f87171;font-weight:700;")
            self.log_queue.put(
                f"Pico plunger calibration rejected (range too small: {span}). "
                "Try pulling farther then releasing."
            )
            return
        self.pico_plunger_has_cal = True
        if hasattr(self, "pico_plunger_cal_status"):
            self.pico_plunger_cal_status.setText(
                f"CALIBRATED (${self.pico_plunger_cal_min}..${self.pico_plunger_cal_max})"
            )
            self.pico_plunger_cal_status.setStyleSheet("color:#22c55e;font-weight:700;")
        if hasattr(self, "pico_plunger_help_label"):
            self.pico_plunger_help_label.setText(
                "CALIBRATED. If needed, click Send To Pico to store the calibration on the device."
            )
            self.pico_plunger_help_label.setStyleSheet("color:#22c55e;font-weight:700;")
        self.log_queue.put(
            f"Pico plunger calibration applied: min={self.pico_plunger_cal_min} max={self.pico_plunger_cal_max}."
        )

    def _reset_pico_plunger_calibration(self):
        self.pico_plunger_calibrating = False
        self.pico_plunger_has_cal = False
        self.pico_plunger_cal_min = 0
        self.pico_plunger_cal_max = 32767
        self.pico_plunger_live_min = 0
        self.pico_plunger_live_max = 32767
        self.pico_plunger_live_initialized = False
        if hasattr(self, "pico_plunger_cal_status"):
            self.pico_plunger_cal_status.setText("Not calibrated")
            self.pico_plunger_cal_status.setStyleSheet("color:#9aa4b2;")
        if hasattr(self, "pico_plunger_help_label"):
            self.pico_plunger_help_label.setText(
                "Plunger guidance: click Calibrate Plunger, pull and release twice, then click Apply Calibration."
            )
            self.pico_plunger_help_label.setStyleSheet("color:#9aa4b2;")
        self.log_queue.put("Pico plunger calibration reset.")

    def _send_pico_plunger_calibration_to_device(self):
        if not self.pico_plunger_has_cal:
            QMessageBox.warning(
                self,
                "Pico Plunger Calibration",
                "No calibration to send.\n\nUse Calibrate Plunger and Apply Calibration first.",
            )
            return

        cal_min = int(self.pico_plunger_cal_min)
        cal_max = int(self.pico_plunger_cal_max)
        cal_zero = cal_min

        def task():
            try:
                self._pico_vendor_set_plunger_calibration(cal_min, cal_zero, cal_max)
                self.log_queue.put(
                    f"Pico plunger calibration saved to device: min={cal_min} zero={cal_zero} max={cal_max}."
                )
                self.log_queue.put((UI_SHOW_INFO_DIALOG, "Pico Plunger Calibration", "Calibration sent to Pico and saved."))
            except Exception as e:
                self.log_queue.put(f"Pico plunger calibration save failed: {e}")
                self.log_queue.put((UI_SHOW_INFO_DIALOG, "Pico Plunger Calibration", f"Failed to save calibration.\n\n{e}"))

        self._run_async(task)

    def _plunger_sample_value(self, reading):
        if not isinstance(reading, dict):
            return 0
        raw_pos = int(reading.get("raw_pos", 0))
        z = int(reading.get("z", 0))
        if raw_pos > 0:
            return max(0, raw_pos)
        return max(0, z)

    def _plunger_percent_from_sample(self, sample: int):
        z_val = max(0, int(sample))
        if self.pico_plunger_has_cal:
            lo = int(self.pico_plunger_cal_min)
            hi = int(self.pico_plunger_cal_max)
            span = max(1, hi - lo)
            return int(max(0, min(100, round(((z_val - lo) / span) * 100.0))))
        if not self.pico_plunger_live_initialized:
            self.pico_plunger_live_min = z_val
            self.pico_plunger_live_max = z_val + 1
            self.pico_plunger_live_initialized = True
        self.pico_plunger_live_min = min(int(self.pico_plunger_live_min), z_val)
        self.pico_plunger_live_max = max(int(self.pico_plunger_live_max), z_val)
        span = max(1, int(self.pico_plunger_live_max) - int(self.pico_plunger_live_min))
        return int(max(0, min(100, round(((z_val - int(self.pico_plunger_live_min)) / span) * 100.0))))

    def _plunger_percent_from_z(self, z: int):
        # Backward-compatible wrapper for existing call sites.
        return self._plunger_percent_from_sample(z)

    def _pico_button_source_label(self, desc):
        st = int(desc.get("source_type", 0))
        u = int(desc.get("source_unit", 0))
        p = int(desc.get("source_port", 0))
        if st == 0x01:
            return f"GP{p}"
        if st == 0x02:
            return "BOOTSEL"
        if st == 0x03:
            return f"PCA9555[{u}] P{p}"
        if st == 0x04:
            return f"74HC165[{u}] P{p}"
        if st == 0x05:
            return f"Accel[{u}:{p}]"
        if st == 0x06:
            return f"Plunger[{u}:{p}]"
        if st == 0x07:
            return "ZBLaunch"
        if st == 0x08:
            return "IR"
        if st == 0x09:
            return "Clock"
        if st == 0x0A:
            return f"OutPort {p}"
        if st == 0x0C:
            return f"ADC {p}"
        return f"Source {st}:{u}:{p}"

    def _pico_input_row_text(self, desc):
        idx = int((desc or {}).get("index", 0))
        st = int((desc or {}).get("source_type", 0))
        u = int((desc or {}).get("source_unit", 0))
        p = int((desc or {}).get("source_port", 0))
        if st == 0x01:
            gp_port = f"GPIO GP{p}"
        elif st == 0x0C:
            gp_port = f"ADC {p}"
        else:
            gp_port = self._pico_button_source_label(desc)
        return f"Button {idx:02d}  -  GPIO/Port: {gp_port}  (src {st}:{u}:{p})"

    def _pico_default_action_specs(self):
        use_cmd = sys.platform == "darwin"
        magna_l = "left command" if use_cmd else "left ctrl"
        magna_r = "right command" if use_cmd else "right ctrl"
        return [
            ("start", "Start", "1"),
            ("coin", "Coin", "5"),
            ("rom_menu", "ROM Menu", "7"),
            ("open_door", "Open Door", "home"),
            ("vol_up", "ROM Volume Up", "8"),
            ("vol_down", "ROM Volume Down", "9"),
            ("plunger", "Pull Plunger", "enter"),
            ("left_flipper", "Left Flipper", "left shift"),
            ("right_flipper", "Right Flipper", "right shift"),
            ("left_magna", "Left Magna Save", magna_l),
            ("right_magna", "Right Magna Save", magna_r),
            ("quit", "Quit", "q"),
        ]

    def _normalize_pico_key_name(self, key: str):
        return re.sub(r"\s+", " ", (key or "").strip().lower())

    def _source_to_binding_text(self, src):
        if not isinstance(src, dict):
            return "(not assigned)"
        st = self._normalize_pico_key_name(str(src.get("type", "")))
        if st == "gpio":
            gp = src.get("gp")
            return f"GPIO GP{gp}" if gp is not None else "GPIO"
        if st == "adc":
            adc = src.get("adc", "")
            return f"ADC {adc}" if adc else "ADC"
        if st == "pico_input":
            lbl = (src.get("label", "") or "").strip()
            if lbl:
                return lbl
            s_type = int(src.get("source_type", -1))
            s_unit = int(src.get("source_unit", -1))
            s_port = int(src.get("source_port", -1))
            return f"Source {s_type}:{s_unit}:{s_port}"
        return f"{src}"

    def _source_from_desc_for_json(self, desc):
        st = int(desc.get("source_type", 0))
        u = int(desc.get("source_unit", 0))
        p = int(desc.get("source_port", 0))
        if st == 0x01:
            return {"type": "gpio", "gp": p}
        if st == 0x0C:
            return {"type": "adc", "adc": f"pico_adc[{p}]"}
        return {
            "type": "pico_input",
            "source_type": st,
            "source_unit": u,
            "source_port": p,
            "label": self._pico_button_source_label(desc),
        }

    def _is_json_writable_source(self, src):
        if not isinstance(src, dict):
            return False
        st = self._normalize_pico_key_name(str(src.get("type", "")))
        return st in {"gpio", "adc"}

    def _is_desc_pressed(self, desc, raw_state):
        """Interpret a raw vendor button-state byte using the descriptor polarity."""
        active_high = int((desc or {}).get("source_active_high", 1))
        bit = 1 if int(raw_state) != 0 else 0
        return bit != 0 if active_high else bit == 0

    def _pick_capture_hit_index(self, prev_states, curr_states):
        """Choose the best candidate index for interactive capture from two state snapshots."""
        if not self.pico_input_descs:
            return -1
        limit = min(len(curr_states or []), len(prev_states or []), len(self.pico_input_descs))
        if limit <= 0:
            return -1

        # 1) Preferred: rising edge to pressed according to descriptor polarity.
        for i in range(limit):
            desc = self.pico_input_descs[i]
            was_pressed = self._is_desc_pressed(desc, prev_states[i])
            now_pressed = self._is_desc_pressed(desc, curr_states[i])
            if (not was_pressed) and now_pressed:
                return i

        # 2) Toggle sources may only flip state; capture on any raw change.
        for i in range(limit):
            if int(curr_states[i]) != int(prev_states[i]):
                desc = self.pico_input_descs[i]
                if self._is_toggle_input_desc(desc):
                    return i

        # 3) Fallback: first raw-state change.
        for i in range(limit):
            if int(curr_states[i]) != int(prev_states[i]):
                return i

        # 4) Last fallback: exactly one currently-pressed input.
        active = []
        for i in range(limit):
            desc = self.pico_input_descs[i]
            if self._is_desc_pressed(desc, curr_states[i]):
                active.append(i)
        if len(active) == 1:
            return active[0]

        # 5) Polarity-agnostic fallback: if exactly one raw bit is an outlier in
        # the current snapshot (one 1 among 0s, or one 0 among 1s), capture it.
        bits = []
        for i in range(limit):
            bits.append(1 if int(curr_states[i]) != 0 else 0)
        ones = sum(bits)
        zeros = int(limit) - ones
        if ones == 1:
            return bits.index(1)
        if zeros == 1:
            return bits.index(0)

        return -1

    def _desc_source_key(self, desc):
        try:
            st = int((desc or {}).get("source_type", -1))
            su = int((desc or {}).get("source_unit", -1))
            sp = int((desc or {}).get("source_port", -1))
            # Normalize unit for direct Pico GPIO/ADC sources.
            if st in (0x01, 0x0C):
                su = 0
            return (st, su, sp)
        except Exception:
            return (-1, -1, -1)

    def _source_obj_to_key(self, src):
        if not isinstance(src, dict):
            return None
        st = self._normalize_pico_key_name(str(src.get("type", "")))
        if st == "gpio":
            try:
                return (0x01, 0, int(src.get("gp", -1)))
            except Exception:
                return None
        if st == "adc":
            adc_txt = str(src.get("adc", ""))
            m = re.search(r"\[(\d+)\]", adc_txt)
            if m:
                return (0x0C, 0, int(m.group(1)))
            return None
        if st == "pico_input":
            try:
                return (
                    int(src.get("source_type", -1)),
                    int(src.get("source_unit", -1)),
                    int(src.get("source_port", -1)),
                )
            except Exception:
                return None
        return None

    def _refresh_pico_toggle_sources_from_json(self):
        self.pico_toggle_source_keys = set()
        path = (self.pico_fw_json_path.text() or "").strip()
        if not path:
            with contextlib.suppress(Exception):
                self._ensure_pico_json_for_mapping()
            path = (self.pico_fw_json_path.text() or "").strip()
            if not path:
                return
        with contextlib.suppress(Exception):
            _p, _raw, data, _err = self._read_pico_firmware_json()
            if not isinstance(data, dict):
                return
            buttons = data.get("buttons")
            if not isinstance(buttons, list):
                return
            for b in buttons:
                if not isinstance(b, dict):
                    continue
                btype = self._normalize_pico_key_name(str(b.get("type", "")))
                atype = self._normalize_pico_key_name(str((b.get("action") or {}).get("type", "")))
                is_toggle = (btype == "toggle") or (atype == "nightmode")
                if not is_toggle:
                    continue
                key = self._source_obj_to_key(b.get("source"))
                if key is not None:
                    self.pico_toggle_source_keys.add(key)
        # Common Pinscape default: GP5 mapped to night mode toggle.
        # Keep tester display momentary for this source to avoid sticky highlight.
        self.pico_toggle_source_keys.add((0x01, 0, 5))
        self.pico_toggle_source_keys.add((0x0A, 0, 5))

    def _is_toggle_input_desc(self, desc):
        key = self._desc_source_key(desc)
        if key in self.pico_toggle_source_keys:
            return True
        # Extra safety for common default mapping where button index 6 is GP5 toggle.
        try:
            return int((desc or {}).get("index", -1)) == 6 and int((desc or {}).get("source_port", -1)) == 5
        except Exception:
            return False

    def _sources_match_for_binding(self, a, b):
        if not isinstance(a, dict) or not isinstance(b, dict):
            return False
        ta = self._normalize_pico_key_name(str(a.get("type", "")))
        tb = self._normalize_pico_key_name(str(b.get("type", "")))
        if ta != tb:
            return False
        if ta == "gpio":
            return int(a.get("gp", -1)) == int(b.get("gp", -2))
        if ta == "adc":
            return self._normalize_pico_key_name(str(a.get("adc", ""))) == self._normalize_pico_key_name(
                str(b.get("adc", ""))
            )
        if ta == "pico_input":
            return (
                int(a.get("source_type", -1)) == int(b.get("source_type", -2))
                and int(a.get("source_unit", -1)) == int(b.get("source_unit", -2))
                and int(a.get("source_port", -1)) == int(b.get("source_port", -2))
            )
        return a == b

    def _find_button_by_source(self, buttons, source):
        for b in buttons:
            if not isinstance(b, dict):
                continue
            if self._sources_match_for_binding(b.get("source"), source):
                return b
        return None

    def _build_pico_interactive_rows(self):
        if not hasattr(self, "pico_bind_rows_layout"):
            return
        while self.pico_bind_rows_layout.count():
            item = self.pico_bind_rows_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        self.pico_action_rows = {}
        self.pico_action_order = []
        for action_id, label, key_default in self._pico_default_action_specs():
            row_wrap = QWidget()
            row = QHBoxLayout(row_wrap)
            row.setContentsMargins(0, 0, 0, 0)
            title = QLabel(label)
            title.setMinimumWidth(130)
            row.addWidget(title)
            key_edit = QLineEdit(key_default)
            key_edit.setPlaceholderText("key name")
            key_edit.setMaximumWidth(140)
            row.addWidget(key_edit)
            source_lbl = QLabel("(not assigned)")
            source_lbl.setStyleSheet("color:#9aa4b2;")
            source_lbl.setMinimumWidth(220)
            row.addWidget(source_lbl, 1)
            cap_btn = QPushButton("Capture")
            cap_btn.clicked.connect(lambda _checked=False, aid=action_id: self._arm_pico_interactive_capture(aid))
            row.addWidget(cap_btn)
            clear_btn = QPushButton("Clear")
            clear_btn.clicked.connect(lambda _checked=False, aid=action_id: self._clear_pico_interactive_binding(aid))
            row.addWidget(clear_btn)
            self.pico_bind_rows_layout.addWidget(row_wrap)
            self.pico_action_order.append(action_id)
            self.pico_action_rows[action_id] = {
                "key": key_edit,
                "source": source_lbl,
                "capture": cap_btn,
                "title": title,
            }
            self.pico_interactive_bindings[action_id] = {"key": key_default, "source": None, "desc": None}
        self.pico_bind_rows_layout.addStretch(1)

    def _set_pico_bind_status(self, text: str, good: bool = False, warn: bool = False):
        if not hasattr(self, "pico_bind_status"):
            return
        color = "#9aa4b2"
        if good:
            color = "#22c55e"
        elif warn:
            color = "#f59e0b"
        self.pico_bind_status.setText(text)
        self.pico_bind_status.setStyleSheet(f"color:{color};font-weight:600;")

    def _action_label_by_id(self, action_id: str):
        for aid, lbl, _k in self._pico_default_action_specs():
            if aid == action_id:
                return lbl
        return action_id

    def _update_pico_interactive_row(self, action_id: str):
        row = self.pico_action_rows.get(action_id, {})
        binding = self.pico_interactive_bindings.get(action_id, {})
        key_val = binding.get("key", "")
        src = binding.get("source")
        if row.get("key") is not None:
            txt = (row["key"].text() or "").strip()
            if txt:
                key_val = txt
            row["key"].setText(key_val or "")
        if row.get("source") is not None:
            row["source"].setText(self._source_to_binding_text(src))
            if src:
                row["source"].setStyleSheet("color:#22c55e;font-weight:700;")
            else:
                row["source"].setStyleSheet("color:#9aa4b2;")
        self.pico_interactive_bindings[action_id] = {
            "key": key_val,
            "source": src,
            "desc": binding.get("desc"),
        }

    def _load_pico_interactive_defaults(self):
        self._build_pico_interactive_rows()
        path = (self.pico_fw_json_path.text() or "").strip()
        if path:
            with contextlib.suppress(Exception):
                _p, _raw, data, _err = self._read_pico_firmware_json()
                if isinstance(data, dict):
                    self._prefill_pico_interactive_from_json(data)
        for aid in self.pico_action_order:
            self._update_pico_interactive_row(aid)
        self._set_pico_bind_status("Defaults loaded. Click Capture on an action, then press the physical button.", warn=True)

    def _prefill_pico_interactive_from_json(self, data):
        buttons = data.get("buttons") if isinstance(data, dict) else None
        if not isinstance(buttons, list):
            return
        key_to_action = {}
        for aid, _lbl, key in self._pico_default_action_specs():
            key_to_action.setdefault(self._normalize_pico_key_name(key), []).append(aid)

        used = set()
        for b in buttons:
            if not isinstance(b, dict):
                continue
            src = b.get("source")
            act = b.get("action", {})
            if not isinstance(src, dict) or not isinstance(act, dict):
                continue
            if self._normalize_pico_key_name(str(act.get("type", ""))) != "key":
                continue
            key = self._normalize_pico_key_name(str(act.get("key", "")))
            name = self._normalize_pico_key_name(str(b.get("name", "")))
            action_id = None
            if "left flipper" in name:
                action_id = "left_flipper"
            elif "right flipper" in name:
                action_id = "right_flipper"
            else:
                for cand in key_to_action.get(key, []):
                    if cand not in used:
                        action_id = cand
                        break
            if not action_id:
                continue
            used.add(action_id)
            cur = self.pico_interactive_bindings.get(action_id, {"key": "", "source": None, "desc": None})
            cur["key"] = str(act.get("key", "")).strip() or cur.get("key", "")
            cur["source"] = src
            self.pico_interactive_bindings[action_id] = cur

    def _arm_pico_interactive_capture(self, action_id: str):
        if not self.pico_input_descs:
            self._load_pico_input_tester()
        self.pico_interactive_capture_action = action_id
        self.pico_interactive_last_states = []
        self._start_pico_input_test()
        self._set_pico_bind_status(f"Capturing {self._action_label_by_id(action_id)}... press the physical button now.", warn=True)

    def _clear_pico_interactive_binding(self, action_id: str):
        cur = self.pico_interactive_bindings.get(action_id, {"key": "", "source": None, "desc": None})
        key_txt = cur.get("key", "")
        row = self.pico_action_rows.get(action_id, {})
        if row.get("key") is not None:
            key_txt = (row["key"].text() or "").strip() or key_txt
        self.pico_interactive_bindings[action_id] = {"key": key_txt, "source": None, "desc": None}
        self._update_pico_interactive_row(action_id)

    def _start_pico_interactive_capture(self):
        if not self.pico_action_rows:
            self._load_pico_interactive_defaults()
        self._start_pico_input_test()
        self._set_pico_bind_status("Capture is active. Click Capture next to an action, then press the button.", warn=True)

    def _stop_pico_interactive_capture(self):
        self.pico_interactive_capture_action = None
        self.pico_interactive_last_states = []
        self._stop_pico_input_test()
        self._set_pico_bind_status("Capture stopped.")

    def _capture_pico_interactive_from_states(self, states):
        if not self.pico_interactive_capture_action:
            self.pico_interactive_last_states = list(states or [])
            return
        if not self.pico_input_descs:
            return
        if not self.pico_interactive_last_states:
            self.pico_interactive_last_states = list(states or [])
            return
        hit = self._pick_capture_hit_index(self.pico_interactive_last_states, states)
        self.pico_interactive_last_states = list(states or [])
        if hit < 0:
            return
        aid = self.pico_interactive_capture_action
        desc = self.pico_input_descs[hit]
        src = self._source_from_desc_for_json(desc)
        cur = self.pico_interactive_bindings.get(aid, {"key": "", "source": None, "desc": None})
        row = self.pico_action_rows.get(aid, {})
        if row.get("key") is not None:
            cur["key"] = (row["key"].text() or "").strip() or cur.get("key", "")
        cur["source"] = src
        cur["desc"] = desc
        self.pico_interactive_bindings[aid] = cur
        self._update_pico_interactive_row(aid)
        self.pico_interactive_capture_action = None
        if self._is_json_writable_source(src):
            self._set_pico_bind_status(
                f"Captured {self._action_label_by_id(aid)} on {self._source_to_binding_text(src)}.",
                good=True,
            )
        else:
            self._set_pico_bind_status(
                f"Captured {self._action_label_by_id(aid)} on {self._source_to_binding_text(src)} "
                "(display only; JSON write not supported for this source type).",
                warn=True,
            )

    def _apply_pico_interactive_bindings_to_json(self):
        if not (self.pico_fw_json_path.text() or "").strip():
            try:
                self._ensure_pico_json_for_mapping()
            except Exception as e:
                QMessageBox.warning(
                    self,
                    "Pico Button Config",
                    f"Could not auto-load Pico config from device.\n\n{e}",
                )
                return False
        try:
            path, _raw, data, _parse_error = self._read_pico_firmware_json()
        except Exception as e:
            QMessageBox.warning(self, "Pico Button Config", f"Could not read JSON.\n\n{e}")
            return False
        if not isinstance(data, dict):
            QMessageBox.warning(self, "Pico Button Config", "JSON file is not editable as an object.")
            return False
        buttons = data.get("buttons")
        if not isinstance(buttons, list):
            buttons = []
            data["buttons"] = buttons

        written = 0
        removed_conflicts = 0
        skipped_unwritable = 0
        for aid in self.pico_action_order:
            row = self.pico_action_rows.get(aid, {})
            cur = self.pico_interactive_bindings.get(aid, {"key": "", "source": None, "desc": None})
            key_txt = (row.get("key").text() if row.get("key") is not None else cur.get("key", "")) or ""
            key_txt = key_txt.strip()
            src = cur.get("source")
            if not src or not key_txt:
                continue
            if not self._is_json_writable_source(src):
                skipped_unwritable += 1
                continue

            # Keep each key assignment unique across sources for managed actions.
            # If this action is assigning e.g. Coin->"5", remove stale mappings of
            # key "5" on other sources so only the intended source triggers it.
            norm_key = self._normalize_pico_key_name(key_txt)
            pruned = []
            for b in buttons:
                if not isinstance(b, dict):
                    continue
                act = b.get("action", {})
                if not isinstance(act, dict):
                    pruned.append(b)
                    continue
                if self._normalize_pico_key_name(str(act.get("type", ""))) != "key":
                    pruned.append(b)
                    continue
                if self._normalize_pico_key_name(str(act.get("key", ""))) != norm_key:
                    pruned.append(b)
                    continue
                ex_src = b.get("source")
                if isinstance(ex_src, dict) and self._sources_match_for_binding(ex_src, src):
                    pruned.append(b)
                else:
                    removed_conflicts += 1
            buttons[:] = pruned

            btn = self._find_button_by_source(buttons, src)
            if btn is None:
                btn = {"source": src, "action": {"type": "key", "key": key_txt}}
                buttons.append(btn)
            else:
                btn["source"] = src
                btn["action"] = {"type": "key", "key": key_txt}
            if aid == "left_flipper" and not btn.get("name"):
                btn["name"] = "left flipper"
            if aid == "right_flipper" and not btn.get("name"):
                btn["name"] = "right flipper"
            cur["key"] = key_txt
            self.pico_interactive_bindings[aid] = cur
            written += 1

        if written <= 0:
            if skipped_unwritable > 0:
                QMessageBox.information(
                    self,
                    "Pico Button Config",
                    "Captured mappings were found, but their source types are not writable to JSON.\n"
                    "Use GPIO/ADC mapped inputs for JSON button export.",
                )
            else:
                QMessageBox.information(self, "Pico Button Config", "No captured mappings to write.")
            return False

        try:
            backup = path.with_suffix(path.suffix + ".bak")
            with contextlib.suppress(Exception):
                backup.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
            path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        except Exception as e:
            QMessageBox.warning(self, "Pico Button Config", f"Failed to write JSON.\n\n{e}")
            return False

        self.pico_fw_json_path.setText(str(path))
        self.log_queue.put(
            f"Pico button config updated: {path} ({written} mapping(s), {removed_conflicts} conflict(s) removed). "
            f"Backup: {backup}"
        )
        self._set_pico_bind_status(f"Saved {written} mapping(s) to {path.name}.", good=True)
        extra = ""
        if skipped_unwritable > 0:
            extra = f"\n\nSkipped {skipped_unwritable} captured mapping(s) with non-JSON-writable source types."
        if removed_conflicts > 0:
            extra += f"\n\nRemoved {removed_conflicts} stale conflicting key mapping(s)."
        QMessageBox.information(
            self,
            "Pico Button Config",
            f"Saved {written} mapping(s) to:\n{path}\n\nA backup was written to:\n{backup}{extra}",
        )
        return True

    def _apply_and_send_pico_interactive_bindings(self):
        if self._apply_pico_interactive_bindings_to_json():
            self._flash_pico_firmware_json()

    def _open_pico_button_config_wizard(self):
        if not self.pico_input_descs:
            self._load_pico_input_tester()
        if not self.pico_input_descs:
            QMessageBox.warning(self, "Pico Button Config", "No Pico input mappings are loaded.")
            return

        if not (self.pico_fw_json_path.text() or "").strip():
            try:
                self._ensure_pico_json_for_mapping()
            except Exception as e:
                self.log_queue.put(f"Pico wizard auto-load config failed: {e}")
                QMessageBox.warning(
                    self,
                    "Pico Button Config",
                    f"Could not auto-load Pico config from device.\n\n{e}\n\n"
                    "You can still map buttons, then use Browse to select a JSON before Apply/Send.",
                )

        self._load_pico_interactive_defaults()
        actions = list(self._pico_default_action_specs())
        for aid, _lbl, _key in actions:
            self._update_pico_interactive_row(aid)

        dlg = QDialog(self)
        dlg.setWindowTitle("Pico Button Config Wizard")
        dlg.resize(760, 540)
        lay = QVBoxLayout(dlg)

        hint = QLabel(
            "Walkthrough: for each action, press the physical cabinet button once.\n"
            "The wizard captures the pressed input and assigns it to that action."
        )
        hint.setWordWrap(True)
        lay.addWidget(hint)

        step_lbl = QLabel("")
        step_lbl.setStyleSheet("color:#7dd3fc;font-weight:700;")
        lay.addWidget(step_lbl)

        status_lbl = QLabel("Click Start Walkthrough.")
        status_lbl.setStyleSheet("color:#9aa4b2;")
        lay.addWidget(status_lbl)

        assign_list = QListWidget()
        assign_list.setMinimumHeight(280)
        lay.addWidget(assign_list, 1)

        controls = QHBoxLayout()
        start_btn = QPushButton("Start Walkthrough")
        capture_btn = QPushButton("Capture Current")
        skip_btn = QPushButton("Skip")
        apply_btn = QPushButton("Apply To JSON")
        send_btn = QPushButton("Apply + Send Config")
        close_btn = QPushButton("Close")
        controls.addWidget(start_btn)
        controls.addWidget(capture_btn)
        controls.addWidget(skip_btn)
        controls.addWidget(apply_btn)
        controls.addWidget(send_btn)
        controls.addStretch(1)
        controls.addWidget(close_btn)
        lay.addLayout(controls)

        state = {
            "idx": 0,
            "armed": False,
            "running": False,
            "last_states": [],
        }

        def set_status(txt: str, good: bool = False, warn: bool = False):
            col = "#9aa4b2"
            if good:
                col = "#22c55e"
            elif warn:
                col = "#f59e0b"
            status_lbl.setStyleSheet(f"color:{col};font-weight:700;")
            status_lbl.setText(txt)

        def render_list():
            assign_list.clear()
            for i, (aid, label, _key) in enumerate(actions, start=1):
                b = self.pico_interactive_bindings.get(aid, {})
                key_txt = (b.get("key") or "").strip()
                src_txt = self._source_to_binding_text(b.get("source"))
                prefix = "->" if (state["running"] and i - 1 == state["idx"]) else "  "
                assign_list.addItem(f"{prefix} {i:02d}. {label:<16} key={key_txt or '(none)'}  source={src_txt}")
            if state["running"] and 0 <= state["idx"] < assign_list.count():
                assign_list.setCurrentRow(state["idx"])
                assign_list.scrollToItem(assign_list.item(state["idx"]))

        def refresh_step():
            if state["idx"] >= len(actions):
                step_lbl.setText("All actions processed.")
                return
            _aid, label, key_default = actions[state["idx"]]
            cur = self.pico_interactive_bindings.get(_aid, {})
            key_txt = (cur.get("key") or key_default).strip()
            step_lbl.setText(f"Step {state['idx'] + 1}/{len(actions)}: Press button for {label} (key: {key_txt})")

        def _action_prompt_values(idx: int):
            aid, label, key_default = actions[idx]
            cur = self.pico_interactive_bindings.get(aid, {})
            key_txt = (cur.get("key") or key_default).strip() or key_default
            return label, key_txt

        def arm_capture_current(show_prompt: bool = False):
            if state["idx"] >= len(actions):
                set_status("Walkthrough complete.", good=True)
                return
            state["armed"] = True
            state["last_states"] = []
            _aid, label, _kd = actions[state["idx"]]
            if show_prompt:
                label, key_txt = _action_prompt_values(state["idx"])
                set_status(
                    f"For {label} ({key_txt}), press a cabinet button now.",
                    warn=True,
                )
            else:
                set_status(f"Listening... press the physical button for {label}.", warn=True)

        def store_capture(hit_index: int):
            if not (0 <= state["idx"] < len(actions)):
                return
            aid, label, _kd = actions[state["idx"]]
            if not (0 <= hit_index < len(self.pico_input_descs)):
                set_status("Capture index out of range.", warn=True)
                return
            desc = self.pico_input_descs[hit_index]
            src = self._source_from_desc_for_json(desc)
            cur = self.pico_interactive_bindings.get(aid, {"key": "", "source": None, "desc": None})
            row = self.pico_action_rows.get(aid, {})
            if row.get("key") is not None:
                cur["key"] = (row["key"].text() or "").strip() or cur.get("key", "")
            cur["source"] = src
            cur["desc"] = desc
            self.pico_interactive_bindings[aid] = cur
            self._update_pico_interactive_row(aid)
            if self._is_json_writable_source(src):
                set_status(f"Captured {label} on {self._source_to_binding_text(src)}.", good=True)
            else:
                set_status(
                    f"Captured {label} on {self._source_to_binding_text(src)} "
                    "(display only; JSON write not supported for this source type).",
                    warn=True,
                )

        poll_timer = QTimer(dlg)

        def poll_inputs():
            if not state["running"] or not state["armed"]:
                return
            try:
                states = self._pico_vendor_query_button_states()
            except Exception as e:
                set_status(f"Polling failed: {e}", warn=True)
                return
            if not state["last_states"]:
                state["last_states"] = list(states or [])
                return
            hit = self._pick_capture_hit_index(state["last_states"], states)
            state["last_states"] = list(states or [])
            if hit < 0:
                return
            state["armed"] = False
            store_capture(hit)
            state["idx"] += 1
            render_list()
            refresh_step()
            if state["idx"] >= len(actions):
                state["running"] = False
                set_status("Walkthrough complete. Click Apply To JSON or Apply + Send Config.", good=True)
                return
            arm_capture_current()

        def start_walkthrough():
            state["idx"] = 0
            state["running"] = True
            state["armed"] = False
            state["last_states"] = []
            render_list()
            refresh_step()
            arm_capture_current()

        def start_capture_for_index(idx: int):
            if not (0 <= idx < len(actions)):
                return
            state["idx"] = idx
            state["running"] = True
            state["armed"] = False
            state["last_states"] = []
            render_list()
            refresh_step()
            arm_capture_current(show_prompt=True)

        def skip_current():
            if not state["running"]:
                return
            state["idx"] += 1
            render_list()
            refresh_step()
            if state["idx"] >= len(actions):
                state["running"] = False
                state["armed"] = False
                set_status("Walkthrough complete. Click Apply To JSON or Apply + Send Config.", good=True)
                return
            arm_capture_current()

        def apply_json():
            self._apply_pico_interactive_bindings_to_json()

        def apply_and_send():
            self._apply_and_send_pico_interactive_bindings()

        start_btn.clicked.connect(start_walkthrough)
        capture_btn.clicked.connect(arm_capture_current)
        skip_btn.clicked.connect(skip_current)
        apply_btn.clicked.connect(apply_json)
        send_btn.clicked.connect(apply_and_send)
        close_btn.clicked.connect(dlg.close)
        assign_list.itemDoubleClicked.connect(lambda item: start_capture_for_index(assign_list.row(item)))
        poll_timer.timeout.connect(poll_inputs)
        poll_timer.start(120)

        def on_finish(_res):
            with contextlib.suppress(Exception):
                poll_timer.stop()

        dlg.finished.connect(on_finish)
        render_list()
        refresh_step()
        dlg.exec()

    def _clear_pico_input_rows(self):
        if not hasattr(self, "pico_input_layout"):
            return
        while self.pico_input_layout.count():
            item = self.pico_input_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self.pico_input_state_widgets = []
        self.pico_last_active_input_index = -1
        self.pico_input_prev_states = []
        self.pico_input_baseline_states = []
        self.pico_input_latched_index = -1
        self.pico_input_latch_release_count = 0
        self.pico_toggle_source_keys = set()

    def _ensure_pico_input_popup(self):
        if self.pico_input_popup is not None:
            return self.pico_input_popup
        dlg = QDialog(self)
        dlg.setWindowTitle("Active Pico Button")
        dlg.setModal(False)
        dlg.setWindowFlag(Qt.Tool, True)
        dlg.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        dlg.resize(500, 230)
        dlg.installEventFilter(self)
        lay = QVBoxLayout(dlg)
        head = QLabel("Live active button info")
        head.setStyleSheet("font-weight:700;color:#7dd3fc;")
        lay.addWidget(head)
        lbl = QLabel("Waiting for button press...")
        lbl.setWordWrap(True)
        lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lbl.setStyleSheet("font-size:14px;")
        lay.addWidget(lbl, 1)
        btn_row = QHBoxLayout()
        stop_btn = QPushButton("Stop Test")
        stop_btn.clicked.connect(self._stop_pico_input_test)
        stop_btn.setAutoDefault(False)
        stop_btn.setDefault(False)
        stop_btn.setFocusPolicy(Qt.NoFocus)
        btn_row.addWidget(stop_btn)
        hide_btn = QPushButton("Hide Popup")
        def _hide_popup():
            self.pico_input_popup_suppressed = True
            dlg.hide()
        hide_btn.clicked.connect(_hide_popup)
        hide_btn.setAutoDefault(False)
        hide_btn.setDefault(False)
        hide_btn.setFocusPolicy(Qt.NoFocus)
        btn_row.addWidget(hide_btn)
        btn_row.addStretch(1)
        lay.addLayout(btn_row)
        self.pico_input_popup = dlg
        self.pico_input_popup_label = lbl
        return dlg

    def eventFilter(self, obj, event):
        # Prevent Esc/Enter/Space coming from keyboard-mapped cabinet buttons from
        # accidentally closing/hiding the live input popup.
        if obj is self.pico_input_popup and event.type() == QEvent.KeyPress:
            key = event.key()
            if key in (Qt.Key_Escape, Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
                return True
        return super().eventFilter(obj, event)

    def _set_pico_input_popup_text(self, text: str):
        dlg = self._ensure_pico_input_popup()
        if self.pico_input_popup_label is not None:
            self.pico_input_popup_label.setText(text or "")
        if self.pico_input_timer.isActive() and (not self.pico_input_popup_suppressed) and not dlg.isVisible():
            dlg.show()
            dlg.raise_()
            dlg.activateWindow()

    def _show_pico_input_popup(self):
        dlg = self._ensure_pico_input_popup()
        self.pico_input_popup_suppressed = False
        if self.pico_input_popup_label is not None:
            self.pico_input_popup_label.setText("Waiting for button press...")
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _hide_pico_input_popup(self):
        if self.pico_input_popup is not None:
            self.pico_input_popup.hide()

    def _build_pico_input_rows(self):
        self._clear_pico_input_rows()
        if not hasattr(self, "pico_input_layout"):
            return
        if not self.pico_input_descs:
            lbl = QLabel("No logical button mappings reported by device.")
            self.pico_input_layout.addWidget(lbl)
            self.pico_input_layout.addStretch(1)
            return

        for d in self.pico_input_descs:
            btn = QPushButton(self._pico_input_row_text(d))
            btn.setEnabled(False)
            btn.setMinimumHeight(30)
            btn.setStyleSheet("text-align:left;font-size:13px;")
            self.pico_input_layout.addWidget(btn)
            self.pico_input_state_widgets.append(btn)
        self.pico_input_layout.addStretch(1)

    def _apply_pico_input_states(self, states):
        if not self.pico_input_state_widgets:
            return
        count = min(len(self.pico_input_state_widgets), len(self.pico_input_descs))
        curr = [int(states[i]) if i < len(states) else 0 for i in range(count)]
        if len(self.pico_input_baseline_states) != count:
            # Use the first observed stable state as "not pressed" baseline.
            self.pico_input_baseline_states = list(curr)
        prev = self.pico_input_prev_states if len(self.pico_input_prev_states) == count else [0] * count
        changed = [i for i in range(count) if curr[i] != prev[i]]
        pressed = []
        for i in range(count):
            desc = self.pico_input_descs[i]
            if self._is_toggle_input_desc(desc):
                # Toggle actions are logical latch states; show them as pulse events.
                if i in changed:
                    pressed.append(i)
            else:
                if curr[i] != self.pico_input_baseline_states[i]:
                    pressed.append(i)
        active_index = -1
        # Keep one button latched while any button remains active, and only release
        # after several consecutive fully-released polls, to suppress flicker.
        if 0 <= int(self.pico_input_latched_index) < count:
            li = int(self.pico_input_latched_index)
            li_is_toggle = self._is_toggle_input_desc(self.pico_input_descs[li])
            if li_is_toggle:
                if li in changed:
                    active_index = li
                    self.pico_input_latch_release_count = 0
                else:
                    self.pico_input_latched_index = -1
                    self.pico_input_latch_release_count = 0
            elif pressed:
                active_index = li
                self.pico_input_latch_release_count = 0
            else:
                self.pico_input_latch_release_count += 1
                if self.pico_input_latch_release_count < int(self.pico_input_release_polls_required):
                    active_index = li
                else:
                    self.pico_input_latched_index = -1
                    self.pico_input_latch_release_count = 0

        if active_index < 0:
            if len(pressed) == 1:
                active_index = pressed[0]
            elif len(pressed) > 1:
                # Prefer a newly changed pressed row when several are down.
                changed_pressed = [i for i in changed if i in pressed]
                active_index = changed_pressed[0] if changed_pressed else pressed[0]
            else:
                active_index = -1
            self.pico_input_latched_index = active_index if active_index >= 0 else -1
            self.pico_input_latch_release_count = 0

        for i, w in enumerate(self.pico_input_state_widgets):
            desc = self.pico_input_descs[i] if i < len(self.pico_input_descs) else {}
            w.setText(self._pico_input_row_text(desc))
            if i == active_index:
                w.setStyleSheet("text-align:left;font-size:13px;background:#16a34a;color:#03140a;font-weight:700;")
            else:
                w.setStyleSheet("text-align:left;font-size:13px;")

        self.pico_input_prev_states = curr
        self.pico_last_active_input_index = active_index if 0 <= int(active_index) < count else -1

        if self.pico_last_active_input_index >= 0:
            i = self.pico_last_active_input_index
            desc = self.pico_input_descs[i]
            idx = int(desc.get("index", i + 1))
            src = self._pico_button_source_label(desc)
            raw = int(curr[i]) if i < len(curr) else 0
            base = int(self.pico_input_baseline_states[i]) if i < len(self.pico_input_baseline_states) else 0
            self._set_pico_input_popup_text(
                f"Button: {idx}\n"
                f"GPIO/Port: {src}\n"
                f"Source: {int(desc.get('source_type', 0))}:{int(desc.get('source_unit', 0))}:{int(desc.get('source_port', 0))}\n"
                f"Raw: {raw}   Baseline: {base}\n"
                f"State: ACTIVE"
            )
        else:
            self._set_pico_input_popup_text("Waiting for button press...")

    def _load_pico_input_tester(self):
        try:
            self.pico_input_descs = self._pico_vendor_query_button_descs()
            self.pico_last_active_input_index = -1
            self.pico_input_prev_states = []
            self.pico_input_baseline_states = []
            self.pico_input_latched_index = -1
            self.pico_input_latch_release_count = 0
            self._refresh_pico_toggle_sources_from_json()
            self._build_pico_input_rows()
            count = len(self.pico_input_descs)
            if hasattr(self, "pico_input_status"):
                self.pico_input_status.setText(f"Loaded {count} input(s)")
            self.log_queue.put(f"Pico input tester loaded: {count} logical button(s).")
        except Exception as e:
            if hasattr(self, "pico_input_status"):
                self.pico_input_status.setText("Load failed")
            self.log_queue.put(f"Pico input tester load failed: {e}")
            QMessageBox.warning(self, "Pico Input Tester", f"Could not load input mappings.\n\n{e}")

    def _poll_pico_input_states(self):
        try:
            if self.pico_input_descs:
                states = self._pico_vendor_query_button_states()
                self._apply_pico_input_states(states)
                self._capture_pico_interactive_from_states(states)
            else:
                states = []
            try:
                pl = self._pico_vendor_query_plunger_reading()
                sample = self._plunger_sample_value(pl)
                if not self.pico_plunger_query_available:
                    self.pico_plunger_query_available = True
                    self.pico_plunger_last_error = ""
                    self.log_queue.put("Pico plunger telemetry restored.")
                if self.pico_plunger_calibrating:
                    self.pico_plunger_cal_min = min(int(self.pico_plunger_cal_min), max(0, int(sample)))
                    self.pico_plunger_cal_max = max(int(self.pico_plunger_cal_max), max(0, int(sample)))
                    if hasattr(self, "pico_plunger_cal_status"):
                        self.pico_plunger_cal_status.setText(
                            f"Calibrating (${self.pico_plunger_cal_min}..${self.pico_plunger_cal_max})"
                        )
                    span = max(1, int(self.pico_plunger_cal_max) - int(self.pico_plunger_cal_min))
                    pct = int(max(0, min(100, round(((int(sample) - int(self.pico_plunger_cal_min)) / span) * 100.0))))
                else:
                    pct = self._plunger_percent_from_sample(sample)
                if hasattr(self, "pico_plunger_bar"):
                    self.pico_plunger_bar.setValue(pct)
                if hasattr(self, "pico_plunger_value"):
                    self.pico_plunger_value.setText(f"{pct}%")
            except Exception as pe:
                msg = str(pe)
                if msg != self.pico_plunger_last_error:
                    self.pico_plunger_last_error = msg
                    self.log_queue.put(f"Pico plunger read unavailable: {msg}")
                self.pico_plunger_query_available = False
                if hasattr(self, "pico_plunger_cal_status"):
                    self.pico_plunger_cal_status.setText("Plunger read unavailable")
                    self.pico_plunger_cal_status.setStyleSheet("color:#f87171;font-weight:700;")
                if hasattr(self, "pico_plunger_value"):
                    self.pico_plunger_value.setText("N/A")
            if hasattr(self, "pico_input_status"):
                pressed = 0
                if len(self.pico_input_baseline_states) == len(self.pico_input_descs):
                    for i in range(len(self.pico_input_descs)):
                        raw = int(states[i]) if i < len(states) else 0
                        if raw != int(self.pico_input_baseline_states[i]):
                            pressed += 1
                self.pico_input_status.setText(f"Running ({pressed} pressed)")
        except Exception as e:
            if self.pico_input_timer.isActive():
                self.pico_input_timer.stop()
            if hasattr(self, "pico_input_status"):
                self.pico_input_status.setText("Stopped (error)")
            self.log_queue.put(f"Pico input polling stopped: {e}")

    def _start_pico_input_test(self, _checked: bool = False, show_popup: bool = True):
        if not self.pico_input_descs:
            self._load_pico_input_tester()
        self.pico_last_active_input_index = -1
        self.pico_input_prev_states = []
        self.pico_input_baseline_states = []
        self.pico_input_latched_index = -1
        self.pico_input_latch_release_count = 0
        self.pico_plunger_live_min = 0
        self.pico_plunger_live_max = 32767
        self.pico_plunger_live_initialized = False
        self.pico_input_popup_suppressed = not bool(show_popup)
        self.pico_input_timer.start(120)
        if show_popup:
            self._show_pico_input_popup()
        else:
            self._hide_pico_input_popup()
        if hasattr(self, "pico_input_status"):
            self.pico_input_status.setText("Running")
        self.log_queue.put("Pico input tester started.")

    def _stop_pico_input_test(self):
        if self.pico_input_timer.isActive():
            self.pico_input_timer.stop()
        self.pico_last_active_input_index = -1
        self.pico_input_prev_states = []
        self.pico_input_baseline_states = []
        self.pico_input_latched_index = -1
        self.pico_input_latch_release_count = 0
        self.pico_plunger_live_min = 0
        self.pico_plunger_live_max = 32767
        self.pico_plunger_live_initialized = False
        self.pico_input_popup_suppressed = False
        self._hide_pico_input_popup()
        if hasattr(self, "pico_input_status"):
            self.pico_input_status.setText("Stopped")
        if hasattr(self, "pico_plunger_bar"):
            self.pico_plunger_bar.setValue(0)
        if hasattr(self, "pico_plunger_value"):
            self.pico_plunger_value.setText("0%")
        self.log_queue.put("Pico input tester stopped.")

    def _flash_pico_json_via_hid(self, data):
        if isinstance(data, dict):
            reports = data.get("hid_reports")
            if reports is None:
                reports = data.get("reports")
            if isinstance(reports, list):
                for idx, row in enumerate(reports, 1):
                    if not isinstance(row, list):
                        raise RuntimeError(f"hid report #{idx} is not a list.")
                    cmd = bytes(self._normalize_hid_byte(v) for v in row)
                    self._try_send_pico_hid_report_iokit(cmd)
                    self.log_queue.put(f"Pico HID report {idx} sent ({len(cmd)} bytes).")
                    time.sleep(0.003)
                return

            if data.get("all_off", False):
                self._try_send_pico_hid_report_iokit(bytes([0x20]))
                self.log_queue.put("Pico HID command sent: all off (0x20).")

            all_on = data.get("all_on_ports", None)
            if all_on is not None:
                count = max(1, min(255, int(all_on)))
                first = 1
                remain = count
                while remain > 0:
                    chunk = min(60, remain)
                    self._try_send_pico_hid_report_iokit(bytes([0x21, chunk, first] + [255] * chunk))
                    first += chunk
                    remain -= chunk
                    time.sleep(0.003)
                self.log_queue.put(f"Pico HID command sent: all on for {count} ports.")

            if "ports" in data:
                self._pico_hid_apply_ports(data.get("ports"))
                self.log_queue.put("Pico HID port map applied from JSON.")
                return

            if not data.get("all_off", False) and all_on is None:
                raise RuntimeError(
                    "Unsupported HID JSON format. Use one of: hid_reports/reports, ports, all_off, all_on_ports."
                )
            return

        if isinstance(data, list):
            # Treat top-level list as hid reports.
            for idx, row in enumerate(data, 1):
                if not isinstance(row, list):
                    raise RuntimeError(f"HID report #{idx} is not a list.")
                cmd = bytes(self._normalize_hid_byte(v) for v in row)
                self._try_send_pico_hid_report_iokit(cmd)
                self.log_queue.put(f"Pico HID report {idx} sent ({len(cmd)} bytes).")
                time.sleep(0.003)
            return

        raise RuntimeError("Unsupported HID JSON data type.")

    def _flash_pico_json_via_serial(self, raw_text: str, data):
        ser = None
        port = ""
        try:
            ser, port = self._open_selected_pico_serial()
            if isinstance(data, dict) and isinstance(data.get("lines"), list):
                for line in data.get("lines"):
                    txt = str(line)
                    payload = (txt + ("" if txt.endswith("\n") else "\n")).encode("utf-8", errors="ignore")
                    ser.write(payload)
                    ser.flush()
                    time.sleep(0.01)
                # Read back response to confirm command acceptance.
                time.sleep(0.2)
                rsp = ser.read(4096).decode("utf-8", errors="ignore")
                return port, rsp

            payload_text = raw_text if raw_text.endswith("\n") else (raw_text + "\n")
            ser.write(payload_text.encode("utf-8", errors="ignore"))
            ser.flush()
            time.sleep(0.25)
            rsp = ser.read(4096).decode("utf-8", errors="ignore")
            return port, rsp
        finally:
            if ser is not None:
                with contextlib.suppress(Exception):
                    ser.close()

    def _wait_for_serial_port(self, preferred_port: str, timeout_s: float = 15.0):
        end = time.time() + max(1.0, float(timeout_s))
        best = (preferred_port or "").strip()
        while time.time() < end:
            ports = serial_ports()
            if best and best in ports:
                return best
            for p in ports:
                low = p.lower()
                if "usbmodem" in low or "usbserial" in low:
                    return p
            if ports:
                return ports[0]
            time.sleep(0.2)
        return ""

    def _flash_pico_firmware_json(self):
        try:
            path, raw, data, parse_error = self._read_pico_firmware_json()
        except Exception as e:
            QMessageBox.warning(self, "Send Pico Config", f"Could not read config file.\n\n{e}")
            return

        self.active_flash_target = "pico"
        if hasattr(self, "pico_log"):
            self.pico_log.clear()

        protocol = self.pico_protocol.currentText().strip()
        selected = self.pico_device_combo.currentData()
        using_hid = protocol.startswith("Pinscape HID") and selected and self._is_pinscape_pico_device(selected)
        using_vendor_config = bool(selected and self._is_pinscape_pico_device(selected))
        cfg_keys = {
            "id",
            "buttons",
            "outputs",
            "serialPorts",
            "keyboard",
            "gamepad",
            "xInput",
            "openPinballDevice",
            "nudge",
            "plunger",
            "nightMode",
        }
        hid_keys = {"hid_reports", "reports", "ports", "all_off", "all_on_ports"}
        is_cfg_obj = isinstance(data, dict) and any(k in data for k in cfg_keys)
        is_hid_obj = isinstance(data, dict) and any(k in data for k in hid_keys)
        is_config_text = bool(parse_error) or is_cfg_obj or (isinstance(data, dict) and not is_hid_obj)
        preferred_port = ""
        if selected:
            preferred_port = (selected.get("serial_port", "") or "").strip()
        # VT/Pinscape config upload does not use BOOTSEL/bootloader mode.
        if is_config_text:
            using_hid = False
            # Pinscape config files should go through the vendor config protocol.
            if using_vendor_config:
                preferred_port = ""

        def task():
            try:
                self.log_queue.put("=== Pico Config Send ===")
                self.log_queue.put(f"Config file: {path}")
                if is_config_text and using_vendor_config:
                    transport = "Pinscape Vendor"
                else:
                    transport = "Pinscape HID" if using_hid else "Serial"
                self.log_queue.put(f"Transport: {transport}")
                if isinstance(data, dict):
                    keys = ", ".join(str(k) for k in list(data.keys())[:12])
                    self.log_queue.put(f"Classifier: {'config' if is_config_text else 'hid-json'} (keys: {keys})")
                if parse_error:
                    self.log_queue.put(f"Note: strict JSON parse failed ({parse_error}); using relaxed/raw mode.")
                if is_config_text:
                    if using_vendor_config:
                        self.log_queue.put("Detected Pinscape/VirtuaTilt config script. Uploading via Pinscape vendor interface.")
                    else:
                        self.log_queue.put("Detected config script. Uploading over serial fallback.")
                if using_hid:
                    if data is None:
                        raise RuntimeError(
                            "HID flash requires parseable JSON commands. "
                            "This file appears to be Pinscape config text; use Serial Template mode."
                        )
                    self._flash_pico_json_via_hid(data)
                    self.log_queue.put("Pico config send complete (HID).")
                elif is_config_text and using_vendor_config:
                    self._pico_vendor_put_config(raw, file_id=0x00)
                    self.log_queue.put("Pico config send complete (Vendor).")
                    # Apply immediately by rebooting into normal run mode.
                    with contextlib.suppress(Exception):
                        reset_args = bytes([0x01])  # SUBCMD_RESET_NORMAL
                        dev = None
                        intf_num = None
                        try:
                            dev, intf_num, ep_out, ep_in = self._open_selected_pico_vendor_usb()
                            self._pico_vendor_send_request(dev, ep_out, ep_in, 0x04, reset_args, b"")
                        finally:
                            if dev is not None and usb_util is not None:
                                with contextlib.suppress(Exception):
                                    if intf_num is not None:
                                        usb_util.release_interface(dev, intf_num)
                                with contextlib.suppress(Exception):
                                    usb_util.dispose_resources(dev)
                    self.log_queue.put("Pico reset command sent to apply new config.")
                else:
                    used_port, rsp = self._flash_pico_json_via_serial(raw, data)
                    self.log_queue.put(f"Pico config payload sent over serial: {used_port}")
                    rsp_clean = (rsp or "").strip()
                    if rsp_clean:
                        self.log_queue.put(f"Device response: {rsp_clean}")
                    low = rsp_clean.lower()
                    if any(k in low for k in ("error", "failed", "invalid", "nack", "exception")):
                        raise RuntimeError(f"Device reported error: {rsp_clean}")
                    if any(k in low for k in ("ok", "saved", "applied", "success", "done", "ack")):
                        self.log_queue.put("Pico config send complete (Serial, acknowledged).")
                    elif not rsp_clean:
                        # Some firmware variants apply config without returning a text ACK.
                        self.log_queue.put("Pico config send complete (Serial, no explicit ACK text).")
                    else:
                        self.log_queue.put("Pico serial response did not include explicit ACK token; assuming success.")
                self.log_queue.put(UI_PICO_FLASH_SUCCESS_TOKEN)
            except Exception as e:
                self.log_queue.put(f"Pico config send FAILED: {e}")
                self.log_queue.put(f"{UI_PICO_FLASH_FAIL_PREFIX}{e}")

        self._run_async(task)

    def _send_pico_port_state(self, port: int, state: int):
        selected = self.pico_device_combo.currentData()
        protocol = self.pico_protocol.currentText().strip()
        if protocol.startswith("Pinscape HID") and selected and self._is_pinscape_pico_device(selected):
            # Prefer Pinscape vendor logical-port command path; fallback to feedback HID.
            # Important: logical ports are ignored while output test mode is enabled.
            p = max(1, min(255, int(port)))
            v = 255 if int(state) else 0
            with contextlib.suppress(Exception):
                self._pico_vendor_set_output_test_mode(False, timeout_ms=0)
                used_idx = self._pico_vendor_set_logical_output_port(p, v)
                self.log_queue.put(f"Pico vendor output cmd sent: port={used_idx} value={v}")
                return selected.get("path", "Pinscape Vendor")

            p = max(1, min(255, int(port)))
            v = 255 if int(state) else 0
            # Compatibility sequence:
            # - 0x22 random-port write (1-based, documented)
            # - 0x21 contiguous block write (single port)
            # - Optional 0-based fallback for firmware variants
            cmds = [
                bytes([0x22, 0x01, p, v]),
                bytes([0x21, 0x01, p, v]),
            ]
            if p > 1:
                cmds.append(bytes([0x22, 0x01, p - 1, v]))
                cmds.append(bytes([0x21, 0x01, p - 1, v]))
            last_err = None
            for cmd in cmds:
                try:
                    self._try_send_pico_hid_report_iokit(cmd)
                    self.log_queue.put(
                        f"Pico HID cmd sent: {[f'0x{b:02x}' for b in cmd]}"
                    )
                    last_err = None
                    break
                except Exception as e:
                    last_err = e
            if last_err is not None:
                raise RuntimeError(f"HID send failed after compatibility attempts: {last_err}")
            return selected.get("path", "Pinscape HID")

        payload = self._decode_cmd_template(
            self.pico_cmd_on.text() if state else self.pico_cmd_off.text(),
            port,
            state,
        )
        if not payload:
            raise RuntimeError("Command template is empty.")
        ser = None
        used_port = ""
        try:
            ser, used_port = self._open_selected_pico_serial()
            ser.write(payload)
            ser.flush()
            return used_port
        finally:
            if ser is not None:
                with contextlib.suppress(Exception):
                    ser.close()

    def _test_pico_output_port(self, port: int):
        p = max(1, int(port))
        pulse_ms = int(self.pico_pulse_ms.value())
        try:
            used_port = self._send_pico_port_state(p, 1)
            self.log_queue.put(f"Pico test: port {p} ON via {used_port}")
            QTimer.singleShot(max(20, pulse_ms), lambda n=p: self._finish_pico_pulse(n))
        except Exception as e:
            self.log_queue.put(f"Pico test FAIL on port {p}: {e}")
            err_txt = str(e)
            hint = ""
            if any(x in err_txt.lower() for x in ("not permitted", "permission", "denied", "0xe000")):
                hint = (
                    "\n\nmacOS HID permissions note:\n"
                    "- Quit VPX/DOF/other apps that may own the HID interface.\n"
                    "- Replug Pico and click Detect again.\n"
                    "- If needed, run this app from Terminal with sudo to verify."
                )
            QMessageBox.warning(self, "Pico Output Test", f"Failed to pulse Pico port {p}.\n\n{e}{hint}")

    def _finish_pico_pulse(self, port: int):
        try:
            used_port = self._send_pico_port_state(port, 0)
            self.log_queue.put(f"Pico test: port {port} OFF via {used_port}")
        except Exception as e:
            self.log_queue.put(f"Pico pulse finish failed (port {port}): {e}")

    def _test_pico_all_outputs(self, on: bool):
        count = int(self.pico_port_count.value())
        state = 1 if on else 0
        try:
            selected = self.pico_device_combo.currentData()
            protocol = self.pico_protocol.currentText().strip()
            last_port = selected.get("path", "Pinscape HID") if selected else ""
            for p in range(1, count + 1):
                last_port = self._send_pico_port_state(p, state)
                time.sleep(0.005)
            self.log_queue.put(f"Pico: all {count} outputs set {'ON' if on else 'OFF'} via {last_port}")
        except Exception as e:
            self.log_queue.put(f"Pico all-{'on' if on else 'off'} failed: {e}")
            QMessageBox.warning(
                self,
                "Pico Output Test",
                f"Failed to set all Pico outputs {'on' if on else 'off'}.\n\n{e}",
            )

    def _build_sainsmart_ui(self):
        layout = self._create_tab_layout(
            self.sainsmart_tab,
            "Sainsmart",
            "Configure FTDI-based Sainsmart controller settings and channel mapping.",
            "sainsmart",
            ["Sainsmart.jpg", "sainsmart.jpg", "sainsmart.png"],
        )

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
        self._set_preview_image(
            self.sainsmart_preview,
            [s_path.name] if s_path else [],
            "Sainsmart image",
            fit_mode="contain",
        )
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
        self.sain_udev_btn = QPushButton("Create Udev Rule")
        self.sain_udev_btn.clicked.connect(self._create_sainsmart_udev_rule)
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
        controller_form.addRow("", self.sain_udev_btn)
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
        tab_layout = self._create_tab_layout(
            self.config_tab,
            "Cabinet Configurator",
            "Build and preview cabinet XML with controllers, toys, and strip mapping.",
            "config",
            ["configuration.png", "tab-config.png", "config.png", "settings-gear.png", "gear.png"],
            image_scale=0.72,
            image_fit_mode="contain",
        )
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
        self.ctrl_use_compression.setChecked(True)
        self.ctrl_test_on_connect = QCheckBox("Test on connect (RGB display on startup)")
        self.ctrl_test_on_connect.setChecked(True)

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
        strip_form.addRow("DOF Port", self.strip_output_input)
        strips_layout.addLayout(strip_form)

        # Auto-save strip edits so users do not need to click an update button.
        self.strip_name.editingFinished.connect(self._autosave_selected_strip_from_form)
        self.strip_width.valueChanged.connect(self._autosave_selected_strip_from_form)
        self.strip_height.valueChanged.connect(self._autosave_selected_strip_from_form)
        self.strip_arrangement.currentTextChanged.connect(self._autosave_selected_strip_from_form)
        self.strip_color_order.currentTextChanged.connect(self._autosave_selected_strip_from_form)
        self.strip_curve.editingFinished.connect(self._autosave_selected_strip_from_form)
        self.strip_brightness.valueChanged.connect(self._autosave_selected_strip_from_form)
        self.strip_output_controller.currentTextChanged.connect(self._autosave_selected_strip_from_form)
        self.strip_output_input.currentIndexChanged.connect(self._autosave_selected_strip_from_form)

        strip_btn_row = QHBoxLayout()
        strip_add_btn = QPushButton("Add Strip")
        strip_del_btn = QPushButton("Remove Strip")
        strip_live_btn = QPushButton("Live Preview")
        strip_test_btn = QPushButton("Preview Direction")
        strip_add_btn.clicked.connect(self._add_strip)
        strip_del_btn.clicked.connect(self._remove_strip)
        strip_live_btn.clicked.connect(self._live_preview_selected_strip_direction)
        strip_test_btn.clicked.connect(self._preview_selected_strip_direction)
        strip_live_btn.setMinimumHeight(40)
        strip_test_btn.setMinimumHeight(40)
        strip_btn_row.addWidget(strip_add_btn)
        strip_btn_row.addWidget(strip_del_btn)
        preview_btn_wrap = QWidget()
        preview_btn_col = QVBoxLayout(preview_btn_wrap)
        preview_btn_col.setContentsMargins(0, 6, 0, 6)
        preview_btn_col.setSpacing(14)
        preview_btn_col.addWidget(strip_live_btn)
        preview_btn_col.addWidget(strip_test_btn)
        preview_btn_col.addStretch(1)
        strip_btn_row.addWidget(preview_btn_wrap)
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
        summary_btn_row = QHBoxLayout()
        summary_btn_row.addWidget(self._make_copy_button(lambda: self.summary.toPlainText(), "cabinet preview"))
        summary_btn_row.addStretch(1)
        preview_layout.addLayout(summary_btn_row)
        outer.addWidget(preview_box, 1)

    def _build_about_ui(self):
        layout = self._create_tab_layout(
            self.about_tab,
            "About Pincab Toolset",
            "Overview and capabilities",
            "about",
            ["about.jpeg", "about.jpg", "about.png", "tab-about.png", "mfpatreon.png"],
        )

        about_box = QGroupBox("Pincab Toolset")
        about_layout = QVBoxLayout(about_box)

        about_text = QLabel(
            "Pincab Toolset is an all-in-one utility for virtual pinball cabinets. "
            "Flash Wemos and Teensy firmware, detect and test LEDWiz/Pinscape Pico outputs, "
            "configure Sainsmart controllers, and generate cabinet.xml with visual previews. "
            "It includes USB diagnostics, per-port testing, input mapping helpers, and a clean "
            "fullscreen interface for fast setup and troubleshooting.\n\n"
            "Major Frenchy"
        )
        about_text.setWordWrap(True)
        about_text.setStyleSheet("font-size: 18px;")
        about_layout.addWidget(about_text)

        patreon_img = self._find_asset_image(["mfpatreon.png", "mfpatreon.jpg", "mfpatreon.jpeg"])
        if patreon_img:
            img_url = patreon_img.resolve().as_uri()
            patreon_label = QLabel(
                f'<a href="https://patreon.com/vpchat"><img src="{img_url}" width="420"></a>'
            )
            patreon_label.setAlignment(Qt.AlignHCenter)
            patreon_label.setOpenExternalLinks(True)
            patreon_label.setTextFormat(Qt.RichText)
            patreon_label.setTextInteractionFlags(Qt.TextBrowserInteraction)
            patreon_label.setToolTip("Open patreon.com/vpchat")
            about_layout.addWidget(patreon_label)

        layout.addWidget(about_box)
        layout.addStretch(1)

    def refresh_all(self):
        self._refresh_display_selector()
        ports = serial_ports()
        esptool = preferred_esptool_cmd()
        teensy = preferred_teensy_cli()

        self.wemos_port.clear()
        self.wemos_port.addItems(ports)
        if ports:
            w_port = self._best_serial_port(ports)
            self.wemos_port.setCurrentText(w_port)
        if hasattr(self, "wemos_detect_status"):
            current_wemos = (self.wemos_port.currentText() or "").strip()
            detected_wemos = (self.wemos_last_detected_port or "").strip()
            if detected_wemos and detected_wemos in ports:
                self._set_detect_status(self.wemos_detect_status, f"Detected: {detected_wemos}", True)
            elif current_wemos and current_wemos in ports and "Detected" in self.wemos_detect_status.text():
                self._set_detect_status(self.wemos_detect_status, f"Detected: {current_wemos}", True)
            else:
                # Do not auto-detect on refresh; only Detect button or a successful query should set connected state.
                self._set_detect_status(self.wemos_detect_status, "Not Detected", False)

        if hasattr(self, "ctrl_port"):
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
                # Do not auto-detect on refresh; only Detect button should set connected state.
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
        if hasattr(self, "pico_flash_btn"):
            self.pico_flash_btn.setEnabled(True)
        if hasattr(self, "pico_fw_show_btn"):
            self.pico_fw_show_btn.setEnabled(True)
        if hasattr(self, "pico_read_device_json_btn"):
            self.pico_read_device_json_btn.setEnabled(True)
        if hasattr(self, "pico_fwinfo_btn"):
            self.pico_fwinfo_btn.setEnabled(True)
        if hasattr(self, "pico_flash_uf2_btn"):
            self.pico_flash_uf2_btn.setEnabled(True)
        if hasattr(self, "pico_uf2_browse_btn"):
            self.pico_uf2_browse_btn.setEnabled(True)
        if hasattr(self, "pico_bootsel_detect_btn"):
            self.pico_bootsel_detect_btn.setEnabled(True)
        if hasattr(self, "pico_bootsel_browse_btn"):
            self.pico_bootsel_browse_btn.setEnabled(True)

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
        if hasattr(self, "pico_flash_btn"):
            self.pico_flash_btn.setEnabled(not busy)
        if hasattr(self, "pico_fw_show_btn"):
            self.pico_fw_show_btn.setEnabled(not busy)
        if hasattr(self, "pico_read_device_json_btn"):
            self.pico_read_device_json_btn.setEnabled(not busy)
        if hasattr(self, "pico_fwinfo_btn"):
            self.pico_fwinfo_btn.setEnabled(not busy)
        if hasattr(self, "pico_flash_uf2_btn"):
            self.pico_flash_uf2_btn.setEnabled(not busy)
        if hasattr(self, "pico_uf2_browse_btn"):
            self.pico_uf2_browse_btn.setEnabled(not busy)
        if hasattr(self, "pico_bootsel_detect_btn"):
            self.pico_bootsel_detect_btn.setEnabled(not busy)
        if hasattr(self, "pico_bootsel_browse_btn"):
            self.pico_bootsel_browse_btn.setEnabled(not busy)

    def _drain_log_queue(self):
        changed = False
        while True:
            try:
                line = self.log_queue.get_nowait()
            except queue.Empty:
                break
            if line == UI_REFRESH_TOKEN:
                self._set_busy(False)
                with contextlib.suppress(Exception):
                    self.refresh_all()
                continue
            if line == UI_PICO_FLASH_SUCCESS_TOKEN:
                with contextlib.suppress(Exception):
                    self._show_pico_flash_success_popup()
                continue
            if isinstance(line, str) and line.startswith(UI_PICO_FLASH_FAIL_PREFIX):
                msg = line[len(UI_PICO_FLASH_FAIL_PREFIX) :]
                with contextlib.suppress(Exception):
                    self._show_pico_flash_failed_popup(msg)
                continue
            if isinstance(line, str) and line.startswith(UI_PICO_TITLE_PREFIX):
                label = line[len(UI_PICO_TITLE_PREFIX) :]
                with contextlib.suppress(Exception):
                    self._set_pico_loaded_json_title(label)
                continue
            if isinstance(line, tuple) and len(line) >= 3 and line[0] == UI_SHOW_TEXT_DIALOG:
                with contextlib.suppress(Exception):
                    banner = str(line[3]) if len(line) >= 4 else ""
                    self._show_text_dialog(str(line[1]), str(line[2]), banner)
                continue
            if isinstance(line, tuple) and len(line) >= 3 and line[0] == UI_SHOW_INFO_DIALOG:
                with contextlib.suppress(Exception):
                    self._show_info_dialog(str(line[1]), str(line[2]))
                continue
            self.log.append(line.rstrip("\n"))
            if self.log_popup_text is not None:
                self.log_popup_text.append(line.rstrip("\n"))
            if self.active_flash_target == "wemos" and hasattr(self, "wemos_log"):
                self.wemos_log.append(line.rstrip("\n"))
            if self.active_flash_target == "teensy" and hasattr(self, "teensy_log"):
                self.teensy_log.append(line.rstrip("\n"))
            if self.active_flash_target == "pico" and hasattr(self, "pico_log"):
                self.pico_log.append(line.rstrip("\n"))
            if hasattr(self, "arnoz_info") and isinstance(line, str):
                txt = line.rstrip("\n")
                low = txt.lower()
                if low.startswith("arnoz ") or "dudescab" in low or "send pwm outputs" in low:
                    self.arnoz_info.append(txt)
            changed = True
        if changed:
            self.log.ensureCursorVisible()
            if self.log_popup_text is not None:
                self.log_popup_text.ensureCursorVisible()
            if self.active_flash_target == "wemos" and hasattr(self, "wemos_log"):
                self.wemos_log.ensureCursorVisible()
            if self.active_flash_target == "teensy" and hasattr(self, "teensy_log"):
                self.teensy_log.ensureCursorVisible()
            if self.active_flash_target == "pico" and hasattr(self, "pico_log"):
                self.pico_log.ensureCursorVisible()
            if hasattr(self, "arnoz_info"):
                self.arnoz_info.ensureCursorVisible()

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

    def _pick_python_for_dudescab_diag(self):
        candidates = []
        env_py = (os.environ.get("PYTHON3") or "").strip()
        if env_py:
            candidates.append(env_py)
        default_py = shutil.which("python3")
        if default_py:
            candidates.append(default_py)
        for p in ("/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3"):
            if p not in candidates:
                candidates.append(p)
        probe = "import hid, serial; print('ok')"
        seen = set()
        for py in candidates:
            if not py or py in seen:
                continue
            seen.add(py)
            try:
                cp = subprocess.run(
                    [py, "-c", probe],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    timeout=4,
                )
                if cp.returncode == 0:
                    return py
            except Exception:
                continue
        return None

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
        if hasattr(self, "pico_input_timer") and self.pico_input_timer.isActive():
            self.pico_input_timer.stop()
            if hasattr(self, "pico_input_status"):
                self.pico_input_status.setText("Stopped (busy)")

        def wrapped():
            try:
                fn()
            finally:
                self.log_queue.put(UI_REFRESH_TOKEN)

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
            # These are read-only queries; avoid the stub flasher so frozen builds
            # don't depend on esptool's bundled stub JSON assets.
            cmds = [
                ["--port", port, "--baud", baud, "--no-stub", "chip-id"],
                ["--port", port, "--baud", baud, "--no-stub", "flash-id"],
                ["--port", port, "--baud", baud, "--no-stub", "read-mac"],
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
            else:
                self.wemos_last_detected_port = port
                self._set_detect_status(self.wemos_detect_status, f"Detected: {port}", True)
            self.log_queue.put("Note: firmware file name/version cannot be reliably read from device flash.")

        self._run_async(task)

    def run_wemos_chase_test(self):
        if serial is None:
            QMessageBox.warning(self, "Wemos Chase Test", "pyserial is missing in this runtime.")
            return
        port = self.wemos_port.currentText().strip()
        if not port:
            QMessageBox.warning(self, "Wemos Chase Test", "Select or detect a Wemos serial port first.")
            return
        try:
            requested_baud = int(self.wemos_baud.currentText().strip() or "921600")
        except Exception:
            requested_baud = 921600

        self.active_flash_target = "wemos"
        if hasattr(self, "wemos_log"):
            self.wemos_log.clear()

        def task():
            try:
                self.log_queue.put("=== Wemos Chase Test ===")
                self.log_queue.put(f"Port: {port}")
                self.log_queue.put("Pattern: ports 1..8, LEDs 1..144 sequentially")
                baud_candidates = []
                for cand in (2000000, requested_baud, 921600, 460800, 230400, 115200):
                    if cand not in baud_candidates:
                        baud_candidates.append(cand)
                self.log_queue.put("Controller baud probe order: " + ", ".join(str(b) for b in baud_candidates))

                strip_len = 144
                brightness = 255
                colors = (
                    (255, 0, 0),
                    (255, 160, 0),
                    (255, 255, 0),
                    (0, 255, 0),
                    (0, 160, 255),
                    (0, 0, 255),
                    (180, 0, 255),
                    (255, 0, 120),
                )

                last_error = None
                used_baud = None
                for baud in baud_candidates:
                    try:
                        self.log_queue.put(f"Trying controller baud: {baud}")
                        with serial.Serial(port=port, baudrate=baud, timeout=0.15, write_timeout=0.25) as ser:
                            try:
                                ser.reset_input_buffer()
                                ser.reset_output_buffer()
                            except Exception:
                                pass
                            time.sleep(0.06)

                            self._send_wemos_cmd(ser, b"L" + self._word_be(strip_len))
                            for output_index in range(8):
                                self._send_wemos_cmd(ser, b"Z" + bytes([output_index, 7]) + self._word_be(strip_len))
                                self._send_wemos_cmd(ser, b"B" + bytes([output_index, 7, brightness]))

                            for output_index in range(8):
                                strip_start = output_index * strip_len
                                cr, cg, cb = colors[output_index % len(colors)]
                                for local_idx in range(strip_len):
                                    self._send_wemos_cmd(ser, b"C")
                                    self._send_wemos_cmd(
                                        ser,
                                        b"F" + self._word_be(strip_start + local_idx) + self._word_be(1) + bytes([cr, cg, cb]),
                                    )
                                    self._send_wemos_cmd(ser, b"O")
                                    time.sleep(0.003)

                            self._send_wemos_cmd(ser, b"C")
                            self._send_wemos_cmd(ser, b"O")
                        used_baud = baud
                        break
                    except Exception as e:
                        last_error = e
                        self.log_queue.put(f"Controller baud {baud} failed: {e}")

                if used_baud is None:
                    raise RuntimeError(str(last_error) if last_error else "No controller baud responded.")
                self.wemos_last_detected_port = port
                self._set_detect_status(self.wemos_detect_status, f"Detected: {port}", True)
                self.log_queue.put(f"Wemos chase test complete on {port} at {used_baud} baud.")
            except Exception as e:
                self.log_queue.put(f"Wemos chase test failed: {e}")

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
                    matches_filter = tokens is None or any(token in haystack for token in tokens)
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
        devices = self._collect_usb_devices_by_tokens(["teensy", "pjrc", "0x16c0"])
        return [dev for dev in devices if self._looks_like_teensy_usb_device(dev)]

    def _collect_wemos_usb_devices(self):
        devices = self._collect_usb_devices_by_tokens(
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
        return [dev for dev in devices if self._looks_like_wemos_usb_device(dev)]

    def _looks_like_ledwiz_usb_device(self, dev):
        name = (dev.get("name", "") or "").lower()
        manufacturer = (dev.get("manufacturer", "") or "").lower()
        path = (dev.get("path", "") or "").lower()
        vendor = self._normalize_usb_id_token(dev.get("vendor", ""))
        product = self._normalize_usb_id_token(dev.get("product", ""))
        haystack = f"{name} {manufacturer} {path}"
        # Explicitly exclude Pinscape/RP2040 devices from LEDWiz detection.
        if vendor in ("0x1209", "0x2e8a", "0x239a"):
            return False
        if "pinscapepico" in haystack or "pinscape" in haystack or "rp2040" in haystack:
            return False
        if any(token in haystack for token in ("ledwiz", "groovy game gear", "groovygamegear", "ggg")):
            return True
        if vendor == "0xfafa":
            return True
        # Common clone footprint seen as generic HID with LEDWiz-like IDs.
        if vendor == "0x04d8" and product in ("0xfa64", "0xfa65"):
            return True
        return False

    def _looks_like_pinscape_kl25z_usb_device(self, dev):
        name = (dev.get("name", "") or "").lower()
        manufacturer = (dev.get("manufacturer", "") or "").lower()
        path = (dev.get("path", "") or "").lower()
        vendor = self._normalize_usb_id_token(dev.get("vendor", ""))
        product = self._normalize_usb_id_token(dev.get("product", ""))
        haystack = f"{name} {manufacturer} {path}"
        if vendor == "0x1209" and product == "0xeaea":
            return True
        if "pinscape" in haystack and "pico" not in haystack:
            return True
        if vendor == "0xfafa" and "pinscape" in haystack:
            return True
        return False

    def _collect_ledwiz_usb_devices(self):
        devices = self._collect_usb_devices_by_tokens()
        return [dev for dev in devices if self._looks_like_ledwiz_usb_device(dev)]

    def _collect_pinscape_usb_devices(self):
        devices = self._collect_usb_devices_by_tokens()
        return [dev for dev in devices if self._looks_like_pinscape_kl25z_usb_device(dev)]

    def _collect_hid_devices_linux(self):
        if not sys.platform.startswith("linux"):
            return []
        out = []
        for hidraw in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
            uevent = Path(hidraw) / "device" / "uevent"
            try:
                text = uevent.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            fields = {}
            for line in text.splitlines():
                if "=" not in line:
                    continue
                k, v = line.split("=", 1)
                fields[k.strip()] = v.strip()
            hid_id = fields.get("HID_ID", "")
            m = re.match(r"^[0-9A-Fa-f]{4}:([0-9A-Fa-f]{8}):([0-9A-Fa-f]{8})$", hid_id)
            if not m:
                continue
            try:
                vid = int(m.group(1), 16) & 0xFFFF
                pid = int(m.group(2), 16) & 0xFFFF
            except Exception:
                continue
            devnode = f"/dev/{Path(hidraw).name}"
            out.append(
                {
                    "name": fields.get("HID_NAME", "HID Device") or "HID Device",
                    "vendor": f"0x{vid:04x}",
                    "product": f"0x{pid:04x}",
                    "serial": fields.get("HID_UNIQ", "") or "Unknown",
                    "manufacturer": "Unknown",
                    "path": devnode,
                    "location_id": fields.get("HID_PHYS", "") or "Unknown",
                    "version": "Unknown",
                    "speed": "Unknown",
                    "interface_number": None,
                    "sysfs_path": str((Path(hidraw) / "device").resolve()),
                }
            )
        return out

    def _collect_linux_joystick_devices(self):
        if not sys.platform.startswith("linux"):
            return []

        def _read_first_existing(paths):
            for path in paths:
                try:
                    txt = Path(path).read_text(encoding="utf-8", errors="ignore").strip()
                    if txt:
                        return txt
                except Exception:
                    pass
            return ""

        def _find_usb_attr(start: Path, rel_suffix: str):
            cur = start
            for _ in range(8):
                candidate = cur / rel_suffix
                if candidate.exists():
                    try:
                        txt = candidate.read_text(encoding="utf-8", errors="ignore").strip()
                        if txt:
                            return txt
                    except Exception:
                        pass
                parent = cur.parent
                if parent == cur:
                    break
                cur = parent
            return ""

        out = []
        for js in sorted(glob.glob("/sys/class/input/js*")):
            base = Path(js)
            devnode = f"/dev/input/{base.name}"
            if not os.path.exists(devnode):
                continue
            dev_dir = base / "device"
            name = _read_first_existing([dev_dir / "name", dev_dir / "device" / "name"]) or base.name
            uniq = _read_first_existing([dev_dir / "uniq", dev_dir / "device" / "uniq"])
            vendor = _find_usb_attr(dev_dir, "id/vendor")
            product = _find_usb_attr(dev_dir, "id/product")
            out.append(
                {
                    "path": devnode,
                    "name": name,
                    "serial": uniq or "Unknown",
                    "vendor": f"0x{vendor.lower()}" if vendor else "Unknown",
                    "product": f"0x{product.lower()}" if product else "Unknown",
                    "sysfs_path": str(dev_dir.resolve()),
                }
            )
        return out

    def _collect_linux_event_devices(self):
        if not sys.platform.startswith("linux"):
            return []
        out = []
        for devnode in sorted(glob.glob("/dev/input/event*")):
            base = Path(devnode)
            if not os.path.exists(devnode):
                continue
            dev_dir = Path("/sys/class/input") / base.name / "device"
            try:
                resolved = dev_dir.resolve()
            except Exception:
                resolved = dev_dir
            out.append(
                {
                    "path": devnode,
                    "sysfs_path": str(resolved),
                }
            )
        return out

    def _linux_usb_parent_key(self, sysfs_path: str):
        txt = str(sysfs_path or "").strip()
        if not txt:
            return ""
        m = re.search(r"(/[^/]+:\d+\.\d+)", txt)
        if m:
            return m.group(1)
        m2 = re.search(r"(/[^/]+:\d+\.\d+)$", txt)
        if m2:
            return m2.group(1)
        return txt

    def _linux_usb_device_key(self, sysfs_path: str):
        txt = str(sysfs_path or "").strip()
        if not txt:
            return ""
        parts = [part for part in txt.split("/") if part]
        last_usb_seg = ""
        for idx, part in enumerate(parts):
            if re.fullmatch(r"\d+-\d+(?:\.\d+)*", part):
                last_usb_seg = "/" + "/".join(parts[: idx + 1])
        if last_usb_seg:
            return last_usb_seg
        return self._linux_usb_parent_key(txt)

    def _match_linux_joystick_for_usb_device(self, dev):
        if not sys.platform.startswith("linux"):
            return ""
        vid = self._normalize_usb_id_token(dev.get("vendor", ""))
        pid = self._normalize_usb_id_token(dev.get("product", ""))
        serial = self._serial_norm(dev.get("serial", ""))
        name = (dev.get("name", "") or "").strip().lower()
        candidates = self._collect_linux_joystick_devices()
        parent_hint = self._linux_usb_device_key(dev.get("sysfs_path", ""))

        if parent_hint:
            for cand in candidates:
                if self._linux_usb_device_key(cand.get("sysfs_path", "")) == parent_hint:
                    return cand.get("path", "")

        for cand in candidates:
            if vid and vid != "unknown" and self._normalize_usb_id_token(cand.get("vendor", "")) != vid:
                continue
            if pid and pid != "unknown" and self._normalize_usb_id_token(cand.get("product", "")) != pid:
                continue
            cserial = self._serial_norm(cand.get("serial", ""))
            if serial and serial != "unknown" and cserial and cserial == serial:
                return cand.get("path", "")

        for cand in candidates:
            cname = (cand.get("name", "") or "").strip().lower()
            if "pinscape" in cname and ("pinscape" in name or not name):
                return cand.get("path", "")

        for cand in candidates:
            cname = (cand.get("name", "") or "").strip().lower()
            if "pinscape" in cname:
                return cand.get("path", "")
        return ""

    def _match_linux_event_for_usb_device(self, dev):
        if not sys.platform.startswith("linux"):
            return ""
        parent_hint = self._linux_usb_device_key(dev.get("sysfs_path", ""))
        js_path = (dev.get("joystick_path", "") or "").strip()
        js_sysfs = ""
        if js_path.startswith("/dev/input/js"):
            js_name = Path(js_path).name
            js_sys = Path("/sys/class/input") / js_name / "device"
            if js_sys.exists():
                with contextlib.suppress(Exception):
                    js_sysfs = str(js_sys.resolve())
                if not parent_hint:
                    parent_hint = self._linux_usb_device_key(js_sysfs)
            if js_sys.exists():
                try:
                    sibling_events = []
                    for child in sorted(js_sys.iterdir()):
                        if child.name.startswith("event"):
                            event_node = f"/dev/input/{child.name}"
                            if os.path.exists(event_node):
                                sibling_events.append(event_node)
                    if sibling_events and not parent_hint:
                        return sibling_events[0]
                except Exception:
                    pass
        if not parent_hint:
            return ""
        same_usb = [
            cand for cand in self._collect_linux_event_devices()
            if self._linux_usb_device_key(cand.get("sysfs_path", "")) == parent_hint
        ]
        for cand in same_usb:
            if js_sysfs and str(cand.get("sysfs_path", "")) != js_sysfs:
                return cand.get("path", "")
        for cand in same_usb:
            return cand.get("path", "")
        return ""

    def _collect_hid_devices_macos(self):
        if sys.platform != "darwin":
            return []
        iokit = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/IOKit.framework/IOKit")
        cf = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        k_cf_string_encoding_utf8 = 0x08000100
        k_cf_number_sint32_type = 3

        cf.CFRelease.argtypes = [ctypes.c_void_p]
        cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
        cf.CFStringGetCString.restype = ctypes.c_bool
        cf.CFNumberGetValue.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        cf.CFNumberGetValue.restype = ctypes.c_bool
        cf.CFSetGetCount.argtypes = [ctypes.c_void_p]
        cf.CFSetGetCount.restype = ctypes.c_long
        cf.CFSetGetValues.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        cf.CFSetGetValues.restype = None

        iokit.IOHIDManagerCreate.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        iokit.IOHIDManagerCreate.restype = ctypes.c_void_p
        iokit.IOHIDManagerSetDeviceMatching.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        iokit.IOHIDManagerSetDeviceMatching.restype = None
        iokit.IOHIDManagerOpen.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        iokit.IOHIDManagerOpen.restype = ctypes.c_int
        iokit.IOHIDManagerCopyDevices.argtypes = [ctypes.c_void_p]
        iokit.IOHIDManagerCopyDevices.restype = ctypes.c_void_p
        iokit.IOHIDDeviceGetProperty.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        iokit.IOHIDDeviceGetProperty.restype = ctypes.c_void_p

        def _cf_key(name: str):
            return cf.CFStringCreateWithCString(None, name.encode("utf-8"), k_cf_string_encoding_utf8)

        def _get_int_property(device_ref, key_name: str):
            key = _cf_key(key_name)
            try:
                val = iokit.IOHIDDeviceGetProperty(device_ref, key)
            finally:
                if key:
                    cf.CFRelease(key)
            if not val:
                return None
            out = ctypes.c_int32(0)
            ok = cf.CFNumberGetValue(val, k_cf_number_sint32_type, ctypes.byref(out))
            if not ok:
                return None
            return int(out.value)

        def _get_str_property(device_ref, key_name: str):
            key = _cf_key(key_name)
            try:
                val = iokit.IOHIDDeviceGetProperty(device_ref, key)
            finally:
                if key:
                    cf.CFRelease(key)
            if not val:
                return ""
            buf = ctypes.create_string_buffer(256)
            ok = cf.CFStringGetCString(val, buf, len(buf), k_cf_string_encoding_utf8)
            if not ok:
                return ""
            return buf.value.decode("utf-8", errors="ignore")

        mgr = iokit.IOHIDManagerCreate(None, 0)
        if not mgr:
            return []
        out = []
        devices_set = None
        try:
            iokit.IOHIDManagerSetDeviceMatching(mgr, None)
            iokit.IOHIDManagerOpen(mgr, 0)
            devices_set = iokit.IOHIDManagerCopyDevices(mgr)
            if not devices_set:
                return []
            count = cf.CFSetGetCount(devices_set)
            if count <= 0:
                return []
            values = (ctypes.c_void_p * count)()
            cf.CFSetGetValues(devices_set, values)
            for dev_ref in values:
                vid = _get_int_property(dev_ref, "VendorID")
                pid = _get_int_property(dev_ref, "ProductID")
                if vid is None or pid is None:
                    continue
                product_name = _get_str_property(dev_ref, "Product") or "HID Device"
                manufacturer = _get_str_property(dev_ref, "Manufacturer") or "Unknown"
                serial = _get_str_property(dev_ref, "SerialNumber") or "Unknown"
                transport = _get_str_property(dev_ref, "Transport") or "Unknown"
                location = _get_int_property(dev_ref, "LocationID")
                out.append(
                    {
                        "name": product_name,
                        "vendor": f"0x{int(vid) & 0xFFFF:04x}",
                        "product": f"0x{int(pid) & 0xFFFF:04x}",
                        "serial": serial,
                        "manufacturer": manufacturer,
                        "path": f"HID/{transport}/{product_name}",
                        "location_id": f"0x{int(location) & 0xFFFFFFFF:08x}" if location is not None else "Unknown",
                        "interface_number": _get_int_property(dev_ref, "InterfaceNumber"),
                        "version": "Unknown",
                        "speed": "Unknown",
                    }
                )
            return out
        finally:
            if devices_set:
                with contextlib.suppress(Exception):
                    cf.CFRelease(devices_set)
            with contextlib.suppress(Exception):
                cf.CFRelease(mgr)

    def _ledwiz_device_label(self, dev):
        name = dev.get("name", "Unknown")
        vendor = self._normalize_usb_id_token(dev.get("vendor", "")) or "unknown"
        product = self._normalize_usb_id_token(dev.get("product", "")) or "unknown"
        serial = (dev.get("serial", "") or "").strip() or "Unknown"
        return f"{name} [{vendor}:{product}] SN={serial}"

    def _detect_ledwiz_devices(self):
        devices = self._collect_ledwiz_usb_devices()
        hid_devices = []
        if sys.platform == "darwin":
            hid_devices = self._collect_hid_devices_macos()
        elif sys.platform.startswith("linux"):
            hid_devices = self._collect_hid_devices_linux()
        hid_ledwiz = [dev for dev in hid_devices if self._looks_like_ledwiz_usb_device(dev)]
        self.ledwiz_profile_initialized = False
        if hid_ledwiz:
            # Merge HID matches not already present from system_profiler.
            seen = {
                (
                    self._normalize_usb_id_token(d.get("vendor", "")),
                    self._normalize_usb_id_token(d.get("product", "")),
                    self._serial_norm(d.get("serial", "")),
                    (d.get("name", "") or "").strip().lower(),
                )
                for d in devices
            }
            for dev in hid_ledwiz:
                key = (
                    self._normalize_usb_id_token(dev.get("vendor", "")),
                    self._normalize_usb_id_token(dev.get("product", "")),
                    self._serial_norm(dev.get("serial", "")),
                    (dev.get("name", "") or "").strip().lower(),
                )
                if key not in seen:
                    seen.add(key)
                    devices.append(dev)

        # Final de-dup in case system_profiler + IOHID reported the same unit multiple times.
        deduped = []
        seen = set()
        for dev in devices:
            key = (
                self._normalize_usb_id_token(dev.get("vendor", "")),
                self._normalize_usb_id_token(dev.get("product", "")),
                self._serial_norm(dev.get("serial", "")),
                (dev.get("path", "") or "").strip().lower(),
            )
            if key in seen:
                continue
            seen.add(key)
            deduped.append(dev)
        devices = deduped

        self.ledwiz_detected_devices = devices
        self.ledwiz_device_combo.clear()

        if not devices:
            self._set_detect_status(self.ledwiz_detect_status, "Not Detected", False)
            self.ledwiz_info.setPlainText(
                "No LEDWiz-like USB devices found.\n"
                "system_profiler and IOHID scans found no usable match."
            )
            self.log_queue.put("LEDWiz detect: no matching USB/HID device found.")
            return

        lines = []
        for idx, dev in enumerate(devices, 1):
            self.ledwiz_device_combo.addItem(self._ledwiz_device_label(dev), dev)
            lines.append(
                f"[{idx}] {self._ledwiz_device_label(dev)}\n"
                f"  Path: {dev.get('path', 'Unknown')}\n"
                f"  Location: {dev.get('location_id', 'Unknown')}"
            )
        self._set_detect_status(self.ledwiz_detect_status, f"Detected: {len(devices)} device(s)", True)
        self.ledwiz_info.setPlainText("\n\n".join(lines))
        self.log_queue.put(f"LEDWiz detect: found {len(devices)} matching USB device(s).")

    def _pinscape_device_label(self, dev):
        name = dev.get("name", "Unknown")
        vendor = self._normalize_usb_id_token(dev.get("vendor", "")) or "unknown"
        product = self._normalize_usb_id_token(dev.get("product", "")) or "unknown"
        serial = (dev.get("serial", "") or "").strip() or "Unknown"
        ports = int(dev.get("pinscape_num_outputs", 0) or 0)
        if ports > 0:
            return f"{name} [{vendor}:{product}] SN={serial} | {ports} ports"
        return f"{name} [{vendor}:{product}] SN={serial}"

    def _pinscape_output_interface_rank(self, dev):
        sysfs_path = str(dev.get("sysfs_path", "") or "")
        path = str(dev.get("path", "") or "")
        score = 0
        if ":1.0/" in sysfs_path or path.endswith("hidraw2"):
            score += 100
        if ":1.1/" in sysfs_path or path.endswith("hidraw3"):
            score -= 20
        name = (dev.get("name", "") or "").lower()
        if "pinscape" in name:
            score += 10
        return score

    def _candidate_pinscape_hidraw_paths(self, selected_device=None):
        selected = selected_device or self.pinscape_device_combo.currentData()
        if not selected:
            return []
        primary = (selected.get("path", "") or "").strip()
        serial = self._serial_norm(selected.get("serial", ""))
        parent_key = self._linux_usb_device_key(selected.get("sysfs_path", ""))
        matches = []
        for dev in self._collect_hid_devices_linux():
            if not self._looks_like_pinscape_kl25z_usb_device(dev):
                continue
            path = (dev.get("path", "") or "").strip()
            if not path.startswith("/dev/hidraw"):
                continue
            score = self._pinscape_output_interface_rank(dev)
            if serial and self._serial_norm(dev.get("serial", "")) == serial:
                score += 50
            if parent_key and self._linux_usb_device_key(dev.get("sysfs_path", "")) == parent_key:
                score += 50
            matches.append((score, path))
        if primary.startswith("/dev/hidraw"):
            matches.append((1000, primary))

        ordered = []
        seen = set()
        for _score, path in sorted(matches, key=lambda item: item[0], reverse=True):
            if path in seen:
                continue
            seen.add(path)
            ordered.append(path)
        return ordered

    def _open_selected_pinscape_hidraw(self, selected_device=None):
        selected = selected_device or self.pinscape_device_combo.currentData()
        if not selected and self.pinscape_detected_devices:
            selected = self.pinscape_detected_devices[0]
        if not selected:
            raise RuntimeError("No Pinscape device selected. Click Detect first.")

        preferred = (selected.get("hidraw_path", "") or selected.get("path", "")).strip()
        if preferred.startswith("/dev/hidraw") and os.path.exists(preferred):
            return preferred

        for candidate in self._candidate_pinscape_hidraw_paths(selected):
            if candidate.startswith("/dev/hidraw") and os.path.exists(candidate):
                return candidate

        raise RuntimeError("No matching Linux hidraw device found for selected Pinscape.")

    def _parse_pinscape_config_reply(self, raw: bytes):
        data = bytes(raw or b"")
        if not data:
            return None
        for marker_idx in (1, 2, 3):
            if len(data) < marker_idx + 5:
                continue
            if (int(data[marker_idx]) & 0xF8) != 0x88:
                continue
            num_outputs = int(data[marker_idx + 1]) | (int(data[marker_idx + 2]) << 8)
            unit_no = (int(data[marker_idx + 3]) | (int(data[marker_idx + 4]) << 8)) + 1
            if 1 <= num_outputs <= 255 and 1 <= unit_no <= 16:
                return {"num_outputs": int(num_outputs), "unit_no": int(unit_no)}
        return None

    def _probe_pinscape_config_linux(self, selected_device=None):
        selected = selected_device or self.pinscape_device_combo.currentData()
        if not selected:
            raise RuntimeError("No Pinscape device selected.")
        last_err = None
        for hidraw_path in self._candidate_pinscape_hidraw_paths(selected):
            fd = None
            try:
                fd = os.open(hidraw_path, os.O_RDWR | os.O_NONBLOCK)
                last_status = None

                def _read_report(timeout_s):
                    deadline = time.time() + timeout_s
                    while time.time() < deadline:
                        try:
                            raw = os.read(fd, 64)
                        except BlockingIOError:
                            time.sleep(0.01)
                            continue
                        if raw:
                            return bytes(raw)
                        time.sleep(0.01)
                    return b""

                status = _read_report(0.20)
                if status:
                    last_status = status

                req = bytes([0x00, 0x41, 0x04, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00])
                wrote = os.write(fd, req)
                if wrote != len(req):
                    raise RuntimeError(f"Short config request write: wrote {wrote}/{len(req)} bytes.")

                for _ in range(16):
                    try:
                        data = _read_report(0.20)
                    except Exception:
                        data = b""
                    if data:
                        last_status = data
                    parsed = self._parse_pinscape_config_reply(data)
                    if parsed is not None:
                        plunger_enabled = False
                        if last_status is not None:
                            for idx in (0, 1, 2):
                                if len(last_status) > idx and ((int(last_status[idx]) & 0x01) != 0):
                                    plunger_enabled = True
                                    break
                        return {
                            "hidraw_path": hidraw_path,
                            "num_outputs": int(parsed["num_outputs"]),
                            "unit_no": int(parsed["unit_no"]),
                            "plunger_enabled": bool(plunger_enabled),
                        }
                last_err = RuntimeError(f"Timed out waiting for config reply on {hidraw_path}")
            except Exception as e:
                last_err = e
            finally:
                if fd is not None:
                    with contextlib.suppress(Exception):
                        os.close(fd)
        raise RuntimeError(str(last_err) if last_err else "Timed out waiting for Pinscape config reply.")

    def _probe_pinscape_config(self, selected_device=None):
        if sys.platform.startswith("linux"):
            return self._probe_pinscape_config_linux(selected_device=selected_device)
        raise RuntimeError("Pinscape auto port-count detection is currently implemented on Linux only.")

    def _read_pinscape_config_var_linux(self, var_id: int, array_index: int = 0, selected_device=None):
        selected = selected_device or self.pinscape_device_combo.currentData()
        if not selected:
            raise RuntimeError("No Pinscape device selected.")
        hidraw_path = self._open_selected_pinscape_hidraw(selected_device=selected)
        fd = None
        try:
            fd = os.open(hidraw_path, os.O_RDWR | os.O_NONBLOCK)

            def _read_report(timeout_s):
                deadline = time.time() + timeout_s
                while time.time() < deadline:
                    try:
                        raw = os.read(fd, 64)
                    except BlockingIOError:
                        time.sleep(0.01)
                        continue
                    if raw:
                        return bytes(raw)
                    time.sleep(0.01)
                return b""

            # Drain any stale status/data reports.
            for _ in range(4):
                with contextlib.suppress(Exception):
                    _read_report(0.02)

            # 65,9 = query config var; second byte = var id; third byte = array index.
            req = bytes([0x00, 65, 9, int(var_id) & 0xFF, int(array_index) & 0xFF, 0x00, 0x00, 0x00, 0x00])
            wrote = os.write(fd, req)
            if wrote != len(req):
                raise RuntimeError(f"Short config-var request write: wrote {wrote}/{len(req)} bytes.")

            last = b""
            for _ in range(20):
                data = _read_report(0.10)
                if not data:
                    continue
                last = data
                for marker_idx in (0, 1, 2):
                    if len(data) < marker_idx + 9:
                        continue
                    word = int(data[marker_idx]) | (int(data[marker_idx + 1]) << 8)
                    if word != 0x9800:
                        continue
                    reply_var = int(data[marker_idx + 2])
                    if reply_var != (int(var_id) & 0xFF):
                        continue
                    vals = [int(data[marker_idx + i]) for i in range(3, 9)]
                    # For array vars, byte 3 is the array index; skip it in the returned value payload.
                    if int(var_id) >= 250:
                        reply_index = vals[0] if vals else 0
                        if reply_index != (int(array_index) & 0xFF):
                            continue
                        vals = vals[1:]
                    while len(vals) < 5:
                        vals.append(0)
                    return vals[:5]
            raise RuntimeError(
                f"Timed out waiting for config var {int(var_id)}[{int(array_index)}] reply on {hidraw_path}. "
                f"Last reply: {list(last) if last else 'none'}"
            )
        finally:
            if fd is not None:
                with contextlib.suppress(Exception):
                    os.close(fd)

    def _read_pinscape_core_config_live(self, selected_device=None):
        info = {
            "night_mode_button": 0,
            "night_mode_output": 0,
            "night_mode_flags": 0,
            "button_count": 0,
            "port_count": 0,
            "input_assignments": {},
            "output_assignments": {},
        }
        for button_num in range(1, 49):
            vals = self._read_pinscape_config_var_linux(254, button_num, selected_device=selected_device)
            keytype = int(vals[1]) if len(vals) > 1 else 0
            keycode = int(vals[2]) if len(vals) > 2 else 0
            role = self._pinscape_button_binding_to_role(keytype, keycode)
            info["button_count"] = max(info["button_count"], button_num)
            if role:
                info["input_assignments"][button_num] = role
        night_vals = self._read_pinscape_config_var_linux(15, 0, selected_device=selected_device)
        if len(night_vals) >= 3:
            info["night_mode_button"] = int(night_vals[0])
            info["night_mode_flags"] = int(night_vals[1])
            info["night_mode_output"] = int(night_vals[2])
            if info["night_mode_button"] > 0:
                info["button_count"] = max(info["button_count"], int(info["night_mode_button"]))
                info["input_assignments"][int(info["night_mode_button"])] = "Night Mode"
            if info["night_mode_output"] > 0:
                info["port_count"] = max(info["port_count"], int(info["night_mode_output"]))
        for port_num in range(1, 129):
            vals = self._read_pinscape_config_var_linux(255, port_num, selected_device=selected_device)
            if vals:
                port_type = int(vals[0]) if len(vals) > 0 else 0
                if port_type != 0:
                    info["port_count"] = max(info["port_count"], port_num)
        return info

    def _pinscape_live_info_lines(self, dev):
        ports_txt = str(dev.get("pinscape_num_outputs", "Unknown"))
        unit_txt = str(dev.get("pinscape_unit_no", "Unknown"))
        plunger_txt = "yes" if dev.get("pinscape_plunger_enabled", False) else "no"
        return [
            self._pinscape_device_label(dev),
            f"Path: {dev.get('path', 'Unknown')}",
            f"Manufacturer: {dev.get('manufacturer', 'Unknown')}",
            f"Location: {dev.get('location_id', 'Unknown')}",
            f"HID Raw: {dev.get('hidraw_path', '(none)') or '(none)'}",
            f"Joystick: {dev.get('joystick_path', '(none)') or '(none)'}",
            f"Event: {dev.get('event_path', '(none)') or '(none)'}",
            f"Unit: {unit_txt}",
            f"Output Ports: {ports_txt}",
            f"Plunger Enabled: {plunger_txt}",
        ]

    def _pinscape_mapping_summary_lines(self, max_items: int | None = None):
        lines = []
        in_count = len(self.pinscape_input_assignments or {})
        out_count = len(self.pinscape_output_assignments or {})
        lines.append(f"Input Mappings Loaded: {in_count}")
        if in_count:
            for idx, button_num in enumerate(sorted(self.pinscape_input_assignments)):
                if max_items is not None and idx >= max_items:
                    lines.append(f"... and {in_count - max_items} more input mappings")
                    break
                lines.append(f"  Button {button_num}: {self.pinscape_input_assignments[button_num]}")
        lines.append(f"Output Mappings Loaded: {out_count}")
        if out_count:
            for idx, port_num in enumerate(sorted(self.pinscape_output_assignments)):
                if max_items is not None and idx >= max_items:
                    lines.append(f"... and {out_count - max_items} more output mappings")
                    break
                lines.append(f"  Port {port_num}: {self.pinscape_output_assignments[port_num]}")
        return lines

    def _read_pinscape_info(self):
        selected = self.pinscape_device_combo.currentData()
        if not selected and getattr(self, "pinscape_detected_devices", None):
            selected = self.pinscape_detected_devices[0]
            if hasattr(self, "pinscape_device_combo") and self.pinscape_device_combo.count() > 0:
                self.pinscape_device_combo.setCurrentIndex(0)
        if not selected:
            QMessageBox.information(self, "Read Pinscape Info", "Detect a Pinscape KL25Z first.")
            return
        try:
            latest_cfg = self._find_latest_local_pinscape_psconfig()
            if sys.platform.startswith("linux"):
                selected["joystick_path"] = self._match_linux_joystick_for_usb_device(selected)
                selected["event_path"] = self._match_linux_event_for_usb_device(selected)
                info = self._probe_pinscape_config(selected_device=selected)
                selected["pinscape_num_outputs"] = int(info.get("num_outputs", 0) or 0)
                selected["pinscape_unit_no"] = int(info.get("unit_no", 0) or 0)
                selected["pinscape_plunger_enabled"] = bool(info.get("plunger_enabled", False))
                selected["hidraw_path"] = info.get("hidraw_path", "")
                if int(selected.get("pinscape_num_outputs", 0) or 0) > 0:
                    self.pinscape_port_count_value = max(
                        1,
                        min(128, int(selected.get("pinscape_num_outputs", 0) or 0)),
                    )
                    self._refresh_pinscape_port_buttons()
                try:
                    live_cfg = self._read_pinscape_core_config_live(selected_device=selected)
                    live_cfg["port_count"] = max(
                        int(live_cfg.get("port_count", 0) or 0),
                        int(selected.get("pinscape_num_outputs", 0) or 0),
                    )
                    self._apply_pinscape_prefill_info(live_cfg, "")
                    self.log_queue.put("Pinscape live core config loaded from board.")
                except Exception as cfg_err:
                    self.log_queue.put(f"Pinscape live core config read failed: {cfg_err}")
                    if latest_cfg is not None:
                        cfg_info = self._parse_pinscape_psconfig(latest_cfg.read_text(encoding="utf-8"))
                        self._apply_pinscape_prefill_info(cfg_info, str(latest_cfg))
                        self.log_queue.put(f"Pinscape mappings fell back to {latest_cfg}")
            if latest_cfg is not None and not self.pinscape_output_assignments:
                cfg_info = self._parse_pinscape_psconfig(latest_cfg.read_text(encoding="utf-8"))
                if cfg_info.get("output_assignments"):
                    self.pinscape_output_assignments = dict(cfg_info.get("output_assignments", {}) or {})
                    self._refresh_pinscape_port_buttons()
                    self._refresh_pinscape_output_legend()
                    self.log_queue.put(f"Pinscape output labels filled from {latest_cfg}")
            self._build_pinscape_button_rows()
            self._refresh_pinscape_port_buttons()
            self._refresh_pinscape_input_legend()
            self._refresh_pinscape_output_legend()
            lines = self._pinscape_live_info_lines(selected)
            lines.extend(["", "Mappings"])
            lines.extend(self._pinscape_mapping_summary_lines(max_items=None))
            if hasattr(self, "pinscape_info"):
                self.pinscape_info.setPlainText("\n".join(lines))
            if hasattr(self, "pinscape_config_summary"):
                source_txt = "Board"
                if latest_cfg is not None and (self.pinscape_input_assignments or self.pinscape_output_assignments):
                    source_txt = f"Mappings from {latest_cfg.name}"
                self.pinscape_config_summary.setText(
                    " | ".join(
                        [
                            f"Unit {selected.get('pinscape_unit_no', 'Unknown')}",
                            f"Outputs {selected.get('pinscape_num_outputs', 'Unknown')}",
                            f"Plunger {'yes' if selected.get('pinscape_plunger_enabled', False) else 'no'}",
                            source_txt,
                        ]
                    )
                )
            self.log_queue.put(f"Pinscape info read: {self._pinscape_device_label(selected)}")
        except Exception as e:
            self.log_queue.put(f"Pinscape info read failed: {e}")
            QMessageBox.warning(self, "Read Pinscape Info", f"Failed to read Pinscape info.\n\n{e}")

    def _detect_pinscape_devices(self):
        hid_devices = []
        if sys.platform == "darwin":
            devices = self._collect_pinscape_usb_devices()
            hid_devices = self._collect_hid_devices_macos()
        elif sys.platform.startswith("linux"):
            devices = []
            hid_devices = self._collect_hid_devices_linux()
        else:
            devices = self._collect_pinscape_usb_devices()
        hid_matches = [dev for dev in hid_devices if self._looks_like_pinscape_kl25z_usb_device(dev)]
        if hid_matches:
            seen = {
                (
                    self._normalize_usb_id_token(d.get("vendor", "")),
                    self._normalize_usb_id_token(d.get("product", "")),
                    self._serial_norm(d.get("serial", "")),
                    self._linux_usb_device_key(d.get("sysfs_path", "")) or str(d.get("location_id", "") or "").strip().lower(),
                )
                for d in devices
            }
            for dev in hid_matches:
                key = (
                    self._normalize_usb_id_token(dev.get("vendor", "")),
                    self._normalize_usb_id_token(dev.get("product", "")),
                    self._serial_norm(dev.get("serial", "")),
                    self._linux_usb_device_key(dev.get("sysfs_path", "")) or str(dev.get("location_id", "") or "").strip().lower(),
                )
                if key not in seen:
                    seen.add(key)
                    devices.append(dev)

        deduped = []
        seen = {}
        for dev in devices:
            key = (
                self._normalize_usb_id_token(dev.get("vendor", "")),
                self._normalize_usb_id_token(dev.get("product", "")),
                self._serial_norm(dev.get("serial", "")),
                self._linux_usb_device_key(dev.get("sysfs_path", "")) or (dev.get("path", "") or "").strip().lower(),
            )
            idx = seen.get(key)
            if idx is None:
                seen[key] = len(deduped)
                deduped.append(dev)
                continue
            cur = deduped[idx]
            if self._pinscape_output_interface_rank(dev) > self._pinscape_output_interface_rank(cur):
                deduped[idx] = dev
        devices = deduped

        self.pinscape_detected_devices = devices
        self.pinscape_device_combo.clear()
        if not devices:
            self._set_detect_status(self.pinscape_detect_status, "Not Detected", False)
            self.pinscape_info.setPlainText(
                "No Pinscape KL25Z devices found.\n"
                "Expected matches include the native Pinscape VID:PID 1209:EAEA or USB descriptors containing Pinscape."
            )
            self.log_queue.put("Pinscape detect: no matching KL25Z USB/HID device found.")
            return

        lines = []
        best_ports = 0
        for idx, dev in enumerate(devices, 1):
            if sys.platform.startswith("linux"):
                dev["joystick_path"] = self._match_linux_joystick_for_usb_device(dev)
                dev["event_path"] = self._match_linux_event_for_usb_device(dev)
                with contextlib.suppress(Exception):
                    info = self._probe_pinscape_config(selected_device=dev)
                    dev["pinscape_num_outputs"] = int(info.get("num_outputs", 0) or 0)
                    dev["pinscape_unit_no"] = int(info.get("unit_no", 0) or 0)
                    dev["pinscape_plunger_enabled"] = bool(info.get("plunger_enabled", False))
                    dev["hidraw_path"] = info.get("hidraw_path", "")
            best_ports = max(best_ports, int(dev.get("pinscape_num_outputs", 0) or 0))
            self.pinscape_device_combo.addItem(self._pinscape_device_label(dev), dev)
            lines.append(f"[{idx}] " + "\n".join(self._pinscape_live_info_lines(dev)))
        self._set_detect_status(self.pinscape_detect_status, f"Detected: {len(devices)} device(s)", True)
        self.pinscape_info.setPlainText("\n\n".join(lines))
        if best_ports > 0:
            self.pinscape_port_count_value = int(best_ports)
        self._refresh_pinscape_port_buttons()
        self.log_queue.put(f"Pinscape detect: found {len(devices)} matching KL25Z device(s).")

    def _open_selected_ledwiz_hidraw(self, selected_device=None):
        selected = selected_device or self.ledwiz_device_combo.currentData()
        if not selected and self.ledwiz_detected_devices:
            selected = self.ledwiz_detected_devices[0]
        if not selected:
            raise RuntimeError("No LEDWiz USB device selected. Click Detect first.")

        path = (selected.get("path", "") or "").strip()
        if path.startswith("/dev/hidraw") and os.path.exists(path):
            return path

        vid = self._normalize_usb_id_token(selected.get("vendor", ""))
        pid = self._normalize_usb_id_token(selected.get("product", ""))
        serial = self._serial_norm(selected.get("serial", ""))
        for dev in self._collect_hid_devices_linux():
            if self._normalize_usb_id_token(dev.get("vendor", "")) != vid:
                continue
            if self._normalize_usb_id_token(dev.get("product", "")) != pid:
                continue
            if serial and serial != "unknown" and self._serial_norm(dev.get("serial", "")) != serial:
                continue
            candidate = (dev.get("path", "") or "").strip()
            if candidate.startswith("/dev/hidraw") and os.path.exists(candidate):
                return candidate
        raise RuntimeError("No matching Linux hidraw device found for selected LEDWiz.")

    def _open_selected_ledwiz_usb(self, selected_device=None):
        _ensure_pyusb_loaded()
        if usb_core is None:
            raise RuntimeError("PyUSB backend is unavailable in this runtime.")
        selected = selected_device or self.ledwiz_device_combo.currentData()
        if not selected and self.ledwiz_detected_devices:
            selected = self.ledwiz_detected_devices[0]
        if not selected:
            raise RuntimeError("No LEDWiz USB device selected. Click Detect first.")

        vid = self._usb_id_to_int(selected.get("vendor", ""), 0)
        pid = self._usb_id_to_int(selected.get("product", ""), 0)
        if vid <= 0 or pid <= 0:
            raise RuntimeError("Selected device has invalid USB vendor/product ID.")

        candidates = list(usb_core.find(find_all=True, idVendor=vid, idProduct=pid) or [])
        if not candidates:
            raise RuntimeError(f"USB open failed for VID:PID {vid:04x}:{pid:04x}.")

        serial_hint = (selected.get("serial", "") or "").strip().lower()
        if serial_hint == "unknown":
            serial_hint = ""
        chosen = candidates[0]
        if serial_hint:
            for cand in candidates:
                try:
                    csn = (cand.serial_number or "").strip().lower()
                except Exception:
                    csn = ""
                if csn and csn == serial_hint:
                    chosen = cand
                    break
        claimed_interfaces = []
        with contextlib.suppress(Exception):
            chosen.set_configuration()
        try:
            cfg = chosen.get_active_configuration()
        except Exception:
            cfg = None
        if cfg is not None and usb_util is not None and sys.platform.startswith("linux"):
            for intf in cfg:
                intf_num = int(intf.bInterfaceNumber)
                detached = False
                try:
                    with contextlib.suppress(Exception):
                        if chosen.is_kernel_driver_active(intf_num):
                            chosen.detach_kernel_driver(intf_num)
                            detached = True
                    usb_util.claim_interface(chosen, intf_num)
                    claimed_interfaces.append((intf_num, detached))
                except Exception:
                    if detached:
                        with contextlib.suppress(Exception):
                            chosen.attach_kernel_driver(intf_num)
        return chosen, claimed_interfaces

    def _try_send_ledwiz_state_mask(self, mask32: int, selected_device=None, iokit_only: bool = False):
        selected = selected_device or self.ledwiz_device_combo.currentData()
        if not selected and self.ledwiz_detected_devices:
            selected = self.ledwiz_detected_devices[0]

        b0 = mask32 & 0xFF
        b1 = (mask32 >> 8) & 0xFF
        b2 = (mask32 >> 16) & 0xFF
        b3 = (mask32 >> 24) & 0xFF
        vendor_id = self._usb_id_to_int((selected or {}).get("vendor", ""), 0)

        # Native LEDWiz devices respond best to the original hidapi/libdof frame
        # shape: 9-byte output reports with a leading report-id byte (0x00).
        native_sba_reports = [bytes([0x00, 0x40, b0, b1, b2, b3, 0x00, 0x00, 0x00])]

        # Compatibility fallbacks for boards that identify as LEDWiz-like but do
        # not behave like a native LEDWiz HID endpoint.
        compat_sba_core = [
            bytes([0x40, b0, b1, b2, b3, 0x04, 0x00, 0x00]),
            bytes([0x40, b0, b1, b2, b3, 0x02, 0x00, 0x00]),
            bytes([0x40, b0, b1, b2, b3, 0x00, 0x00, 0x00]),
        ]
        compat_sba_reports = []
        for core in compat_sba_core:
            compat_sba_reports.append(core)
            compat_sba_reports.append(bytes([0x00]) + core)
        compat_sba_reports.extend(
            [
                bytes([b0, b1, b2, b3, 0x00, 0x00, 0x00, 0x00]),
                bytes([0x00, b0, b1, b2, b3, 0x00, 0x00, 0x00, 0x00]),
            ]
        )

        def _send_reports_with_native_fallback(primary_reports, fallback_reports=None, stage="LEDWiz"):
            try:
                self._send_ledwiz_reports(
                    primary_reports,
                    selected_device=selected,
                    iokit_only=iokit_only,
                )
                return
            except Exception as e:
                if not fallback_reports:
                    raise
                if vendor_id == 0xFAFA and sys.platform.startswith("linux"):
                    self.log_queue.put(f"{stage}: native write failed, retrying compatibility path ({e})")
                    self._send_ledwiz_reports(
                        fallback_reports,
                        selected_device=selected,
                        iokit_only=iokit_only,
                    )
                    return
                raise

        # One-time PBA init: set full brightness profile across 32 ports.
        # Match the known-good libdof/hidapi path, which sends four banks of
        # eight brightness bytes and may require a leading report-id byte.
        if not self.ledwiz_profile_initialized:
            pba_reports = []
            pba_fallback_reports = None
            if vendor_id == 0xFAFA:
                pba_reports = [bytes([0x00] + ([49] * 8)) for _ in range(4)]
                pba_core = bytes([49] * 8)
                pba_fallback_reports = []
                for _ in range(4):
                    pba_fallback_reports.append(pba_core)
                    pba_fallback_reports.append(bytes([0x00]) + pba_core)
            else:
                pba_core = bytes([49] * 8)
                for _ in range(4):
                    pba_reports.append(pba_core)
                    pba_reports.append(bytes([0x00]) + pba_core)
            with contextlib.suppress(Exception):
                _send_reports_with_native_fallback(
                    pba_reports,
                    fallback_reports=pba_fallback_reports,
                    stage="LEDWiz PBA init",
                )
                self.ledwiz_profile_initialized = True

        reports = native_sba_reports if vendor_id == 0xFAFA else compat_sba_reports
        fallback_reports = compat_sba_reports if vendor_id == 0xFAFA else None
        _send_reports_with_native_fallback(
            reports,
            fallback_reports=fallback_reports,
            stage="LEDWiz SBA write",
        )

    def _send_ledwiz_reports(self, reports, selected_device=None, iokit_only: bool = False):
        if sys.platform.startswith("linux"):
            hidraw_error = None
            try:
                hidraw_path = self._open_selected_ledwiz_hidraw(selected_device=selected_device)
                fd = os.open(hidraw_path, os.O_RDWR)
                try:
                    for report in reports:
                        payload = bytes(report or b"")
                        if not payload:
                            continue
                        wrote = os.write(fd, payload)
                        if wrote != len(payload):
                            raise RuntimeError(
                                f"Short hidraw write to {hidraw_path}: wrote {wrote} of {len(payload)} bytes."
                            )
                    return
                finally:
                    os.close(fd)
            except Exception as e:
                hidraw_error = e

        # On macOS, HID devices may block raw libusb writes with Errno 13.
        # Try native IOHID report writes first.
        iokit_error = None
        if sys.platform == "darwin":
            try:
                self._try_send_ledwiz_state_mask_iokit(reports, selected_device=selected_device)
                return
            except Exception as e:
                iokit_error = e
                if iokit_only:
                    raise RuntimeError(f"IOHID write failed: {e}")

        dev = None
        claimed_interfaces = []
        last_error = None
        sent_any = False
        try:
            dev, claimed_interfaces = self._open_selected_ledwiz_usb(selected_device=selected_device)
            for report in reports:
                report_sent = False
                for w_value in (0x0200, 0x0300):
                    try:
                        dev.ctrl_transfer(0x21, 0x09, w_value, 0, report, timeout=700)
                        sent_any = True
                        report_sent = True
                        break
                    except Exception as e:
                        last_error = e
                if report_sent:
                    continue
                with contextlib.suppress(Exception):
                    cfg = dev.get_active_configuration()
                    for intf in cfg:
                        for ep in intf:
                            if usb_util is None:
                                continue
                            if usb_util.endpoint_direction(ep.bEndpointAddress) == usb_util.ENDPOINT_OUT:
                                try:
                                    dev.write(ep.bEndpointAddress, report, timeout=700)
                                    sent_any = True
                                    report_sent = True
                                    break
                                except Exception as e:
                                    last_error = e
                        if report_sent:
                            break
        finally:
            if dev is not None and usb_util is not None:
                for intf_num, detached in claimed_interfaces:
                    with contextlib.suppress(Exception):
                        usb_util.release_interface(dev, intf_num)
                    if detached:
                        with contextlib.suppress(Exception):
                            dev.attach_kernel_driver(intf_num)
                with contextlib.suppress(Exception):
                    usb_util.dispose_resources(dev)

        if sent_any:
            return
        if sys.platform.startswith("linux") and hidraw_error is not None:
            raise RuntimeError(f"Linux hidraw write failed ({hidraw_error}); USB fallback failed ({last_error})")
        if iokit_error is not None:
            raise RuntimeError(f"IOHID write failed ({iokit_error}); libusb fallback failed ({last_error})")
        raise RuntimeError(f"Could not send LEDWiz output report: {last_error}")

    def _try_send_ledwiz_state_mask_iokit(
        self,
        reports,
        selected_device=None,
        broadcast_all: bool = False,
        strict_report_id: bool = False,
        prefer_feature_reports: bool = False,
        preferred_interface=None,
    ):
        selected = selected_device or self.ledwiz_device_combo.currentData()
        if not selected and self.ledwiz_detected_devices:
            selected = self.ledwiz_detected_devices[0]
        if not selected:
            raise RuntimeError("No LEDWiz USB device selected. Click Detect first.")

        vid = self._usb_id_to_int(selected.get("vendor", ""), 0)
        pid = self._usb_id_to_int(selected.get("product", ""), 0)
        serial_hint = (selected.get("serial", "") or "").strip().lower()
        if serial_hint == "unknown":
            serial_hint = ""

        iokit = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/IOKit.framework/IOKit")
        cf = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")

        k_cf_string_encoding_utf8 = 0x08000100
        k_cf_number_sint32_type = 3
        k_iohid_report_type_output = 1

        cf.CFRelease.argtypes = [ctypes.c_void_p]
        cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
        cf.CFStringGetCString.restype = ctypes.c_bool
        cf.CFNumberGetValue.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        cf.CFNumberGetValue.restype = ctypes.c_bool
        cf.CFSetGetCount.argtypes = [ctypes.c_void_p]
        cf.CFSetGetCount.restype = ctypes.c_long
        cf.CFSetGetValues.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        cf.CFSetGetValues.restype = None

        iokit.IOHIDManagerCreate.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        iokit.IOHIDManagerCreate.restype = ctypes.c_void_p
        iokit.IOHIDManagerSetDeviceMatching.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        iokit.IOHIDManagerSetDeviceMatching.restype = None
        iokit.IOHIDManagerOpen.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        iokit.IOHIDManagerOpen.restype = ctypes.c_int
        iokit.IOHIDManagerCopyDevices.argtypes = [ctypes.c_void_p]
        iokit.IOHIDManagerCopyDevices.restype = ctypes.c_void_p
        iokit.IOHIDDeviceGetProperty.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        iokit.IOHIDDeviceGetProperty.restype = ctypes.c_void_p
        iokit.IOHIDDeviceOpen.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        iokit.IOHIDDeviceOpen.restype = ctypes.c_int
        iokit.IOHIDDeviceClose.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        iokit.IOHIDDeviceClose.restype = ctypes.c_int
        iokit.IOHIDDeviceSetReport.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint8),
            ctypes.c_long,
        ]
        iokit.IOHIDDeviceSetReport.restype = ctypes.c_int

        def _cf_key(name: str):
            return cf.CFStringCreateWithCString(None, name.encode("utf-8"), k_cf_string_encoding_utf8)

        def _get_int_property(device_ref, key_name: str):
            key = _cf_key(key_name)
            try:
                val = iokit.IOHIDDeviceGetProperty(device_ref, key)
            finally:
                if key:
                    cf.CFRelease(key)
            if not val:
                return None
            out = ctypes.c_int32(0)
            ok = cf.CFNumberGetValue(val, k_cf_number_sint32_type, ctypes.byref(out))
            if not ok:
                return None
            return int(out.value)

        def _get_str_property(device_ref, key_name: str):
            key = _cf_key(key_name)
            try:
                val = iokit.IOHIDDeviceGetProperty(device_ref, key)
            finally:
                if key:
                    cf.CFRelease(key)
            if not val:
                return ""
            buf = ctypes.create_string_buffer(256)
            ok = cf.CFStringGetCString(val, buf, len(buf), k_cf_string_encoding_utf8)
            if not ok:
                return ""
            return buf.value.decode("utf-8", errors="ignore")

        mgr = iokit.IOHIDManagerCreate(None, 0)
        if not mgr:
            raise RuntimeError("IOHIDManagerCreate failed.")
        devices_set = None
        open_result = 0
        try:
            iokit.IOHIDManagerSetDeviceMatching(mgr, None)
            open_result = iokit.IOHIDManagerOpen(mgr, 0)
            devices_set = iokit.IOHIDManagerCopyDevices(mgr)
            if not devices_set:
                raise RuntimeError(f"IOHIDManagerCopyDevices failed ({open_result}).")

            count = cf.CFSetGetCount(devices_set)
            if count <= 0:
                raise RuntimeError("No HID devices found via IOHID.")
            values = (ctypes.c_void_p * count)()
            cf.CFSetGetValues(devices_set, values)

            candidates = []
            for dev_ref in values:
                dvid = _get_int_property(dev_ref, "VendorID")
                dpid = _get_int_property(dev_ref, "ProductID")
                if dvid != vid or dpid != pid:
                    continue
                dserial = _get_str_property(dev_ref, "SerialNumber").strip().lower()
                if serial_hint and dserial and dserial != serial_hint:
                    continue
                usage_page = _get_int_property(dev_ref, "PrimaryUsagePage")
                usage = _get_int_property(dev_ref, "PrimaryUsage")
                max_out = _get_int_property(dev_ref, "MaxOutputReportSize") or 0
                max_feature = _get_int_property(dev_ref, "MaxFeatureReportSize") or 0
                score = 0
                if usage_page == 1 and usage == 5:  # Game pad
                    score += 100
                elif usage_page == 1 and usage == 4:  # Joystick
                    score += 90
                elif usage_page == 1 and usage == 8:  # Multi-axis controller
                    score += 80
                elif usage_page == 1 and usage == 6:  # Keyboard
                    score -= 100
                elif usage_page == 12 and usage == 1:  # Consumer Control
                    score -= 80
                if max_out >= 8:
                    score += 120
                elif max_out > 0:
                    score -= 20
                score += min(max_out, 64)
                score += min(max_feature, 16)
                candidates.append(
                    {
                        "score": score,
                        "dev_ref": dev_ref,
                        "usage_page": usage_page,
                        "usage": usage,
                        "max_out": max_out,
                        "max_feature": max_feature,
                        "interface_number": _get_int_property(dev_ref, "InterfaceNumber"),
                        "serial": dserial,
                    }
                )

            if not candidates:
                raise RuntimeError(f"No matching HID device for VID:PID {vid:04x}:{pid:04x}.")

            if preferred_interface is not None:
                pref = []
                rest = []
                for c in candidates:
                    if int(c.get("interface_number", -999)) == int(preferred_interface):
                        pref.append(c)
                    else:
                        rest.append(c)
                candidates = pref + rest

            if preferred_interface is not None:
                pref_if = int(preferred_interface)
                candidates.sort(
                    key=lambda item: (
                        0 if int(item.get("interface_number", -999)) == pref_if else 1,
                        -int(item.get("score", 0)),
                    )
                )
            else:
                candidates.sort(key=lambda item: item["score"], reverse=True)
            open_errors = []
            report_errors = []

            success_count = 0
            for cand in candidates:
                selected_dev = cand["dev_ref"]
                usage_page = cand.get("usage_page")
                usage = cand.get("usage")
                max_out = cand.get("max_out")
                open_dev_result = iokit.IOHIDDeviceOpen(selected_dev, 0)
                if open_dev_result != 0:
                    open_errors.append(
                        f"open={open_dev_result} (0x{open_dev_result & 0xFFFFFFFF:08x}) usage={usage_page}:{usage} maxOut={max_out}"
                    )
                    continue
                try:
                    last_err = None
                    cand_success = False
                    for report in reports:
                        attempts = []
                        if strict_report_id and len(report) > 1:
                            # For framed protocols (ex: Dude), first byte is HID report ID.
                            base_payload = bytes(report[1:])
                            full_frame = bytes(report)
                            payload_variants = [base_payload]
                            # Some HID firmwares accept only fixed-size reports.
                            # Try padded variants against reported output/feature sizes.
                            for max_len in (int(max_out or 0), int(cand.get("max_feature") or 0), 64, 63):
                                if max_len <= 0:
                                    continue
                                for target_len in (max_len, max_len - 1):
                                    if target_len > len(base_payload):
                                        payload_variants.append(base_payload + (b"\x00" * (target_len - len(base_payload))))
                            # Deduplicate while preserving order.
                            uniq_payloads = []
                            seen_payloads = set()
                            for pv in payload_variants:
                                if pv in seen_payloads:
                                    continue
                                seen_payloads.add(pv)
                                uniq_payloads.append(pv)
                            full_variants = [full_frame]
                            seen_full = {full_frame}
                            for max_len in (int(max_out or 0), int(cand.get("max_feature") or 0), 65, 64):
                                if max_len <= 0:
                                    continue
                                if max_len > len(full_frame):
                                    fv = full_frame + (b"\x00" * (max_len - len(full_frame)))
                                    if fv not in seen_full:
                                        seen_full.add(fv)
                                        full_variants.append(fv)
                            if prefer_feature_reports:
                                # Style A: report ID passed separately, payload excludes leading report ID.
                                for pv in uniq_payloads:
                                    attempts.append((2, report[0], pv))
                                for pv in uniq_payloads:
                                    attempts.append((k_iohid_report_type_output, report[0], pv))
                                # Style B: full frame includes report ID byte as payload, report ID arg is 0.
                                for fv in full_variants:
                                    attempts.append((2, 0, fv))
                                for fv in full_variants:
                                    attempts.append((k_iohid_report_type_output, 0, fv))
                            else:
                                for pv in uniq_payloads:
                                    attempts.append((k_iohid_report_type_output, report[0], pv))
                                for pv in uniq_payloads:
                                    attempts.append((2, report[0], pv))
                                for fv in full_variants:
                                    attempts.append((k_iohid_report_type_output, 0, fv))
                                for fv in full_variants:
                                    attempts.append((2, 0, fv))
                        else:
                            # OUTPUT report style
                            attempts.append((k_iohid_report_type_output, 0, report))
                            if len(report) > 1:
                                attempts.append((k_iohid_report_type_output, report[0], report[1:]))
                            if len(report) > 1 and report[0] == 0:
                                attempts.append((k_iohid_report_type_output, 0, report[1:]))
                            # FEATURE report style (some firmwares expose writes here)
                            attempts.append((2, 0, report))
                            if len(report) > 1:
                                attempts.append((2, report[0], report[1:]))
                            if len(report) > 1 and report[0] == 0:
                                attempts.append((2, 0, report[1:]))

                        for rep_type, rep_id, payload in attempts:
                            if not payload:
                                continue
                            arr = (ctypes.c_uint8 * len(payload))(*payload)
                            kr = iokit.IOHIDDeviceSetReport(
                                selected_dev, rep_type, int(rep_id), arr, len(payload)
                            )
                            if kr == 0:
                                cand_success = True
                                success_count += 1
                                # Send one successful write per candidate unless broadcasting all reports.
                                if not broadcast_all:
                                    return
                                break
                            last_err = kr
                        if cand_success and not broadcast_all:
                            break
                    if not cand_success:
                        err_hex = "n/a"
                        if last_err is not None:
                            with contextlib.suppress(Exception):
                                err_hex = f"0x{int(last_err) & 0xFFFFFFFF:08x}"
                        report_errors.append(
                            f"setreport={last_err} ({err_hex}) usage={usage_page}:{usage} maxOut={max_out}"
                        )
                finally:
                    with contextlib.suppress(Exception):
                        iokit.IOHIDDeviceClose(selected_dev, 0)

            if success_count > 0:
                return

            if open_errors:
                not_permitted = any("0xe00002e2" in entry for entry in open_errors)
                hint = ""
                if not_permitted:
                    hint = (
                        " (not permitted). This often means macOS blocked this HID interface, "
                        "or another app has ownership."
                    )
                raise RuntimeError(
                    "IOHIDDeviceOpen failed on all matching interfaces"
                    + hint
                    + f". Tried: {' | '.join(open_errors[:4])}"
                )
            raise RuntimeError(
                "IOHIDDeviceSetReport failed on all matching interfaces. "
                f"Tried: {' | '.join(report_errors[:4])}"
            )
        finally:
            if devices_set:
                with contextlib.suppress(Exception):
                    cf.CFRelease(devices_set)
            if mgr:
                with contextlib.suppress(Exception):
                    cf.CFRelease(mgr)

    def _test_ledwiz_output_port(self, port: int):
        p = max(1, min(32, int(port)))
        pulse_ms = int(self.ledwiz_pulse_ms.value())
        mask = 1 << (p - 1)
        try:
            self.log_queue.put(f"LEDWiz test: pulsing port {p} for {pulse_ms} ms")
            self._try_send_ledwiz_state_mask(mask)
            QTimer.singleShot(max(20, pulse_ms), lambda n=p: self._finish_ledwiz_pulse(n))
            self.log_queue.put(f"LEDWiz test PASS: port {p} (pulse scheduled)")
        except Exception as e:
            err_txt = str(e)
            permission_hint = ""
            if "Errno 13" in err_txt or "Access denied" in err_txt or "permission" in err_txt.lower():
                permission_hint = (
                    "\n\nmacOS permissions note:\n"
                    "- HID-class LEDWiz devices are often blocked for raw libusb writes.\n"
                    "- Quit apps that may own the device (DOF, VPX, etc.).\n"
                    "- Replug the device and retry Detect.\n"
                    "- If needed, run this app from Terminal with sudo for a quick verification."
                )
            msg = (
                f"Failed to pulse LEDWiz port {p}.\n\n"
                f"{e}\n\n"
                "Tips:\n"
                "- Click Detect to refresh devices.\n"
                "- Confirm no other app is holding the HID device.\n"
                "- Replug USB and retry."
                + permission_hint
            )
            self.log_queue.put(f"LEDWiz test FAIL on port {p}: {e}")
            QMessageBox.warning(self, "LEDWiz Output Test", msg)

    def _finish_ledwiz_pulse(self, port: int):
        try:
            self._try_send_ledwiz_state_mask(0)
            self.log_queue.put(f"LEDWiz test complete: port {port} off")
        except Exception as e:
            self.log_queue.put(f"LEDWiz pulse finish failed (port {port}): {e}")

    def _ledwiz_all_outputs_off(self):
        try:
            self._try_send_ledwiz_state_mask(0)
            self.log_queue.put("LEDWiz: all 32 outputs set OFF.")
        except Exception as e:
            self.log_queue.put(f"LEDWiz all-off failed: {e}")
            QMessageBox.warning(self, "LEDWiz Output Test", f"Failed to switch all outputs off.\n\n{e}")

    def _ledwiz_all_outputs_on(self):
        try:
            self._try_send_ledwiz_state_mask(0xFFFFFFFF)
            self.log_queue.put("LEDWiz: all 32 outputs set ON.")
        except Exception as e:
            self.log_queue.put(f"LEDWiz all-on failed: {e}")
            QMessageBox.warning(self, "LEDWiz Output Test", f"Failed to switch all outputs on.\n\n{e}")

    def _pinscape_reports_for_state(self, active_values, total_ports: int):
        count = max(1, min(128, int(total_ports)))
        values = [0] * count
        if isinstance(active_values, dict):
            for port, level in active_values.items():
                idx = int(port) - 1
                if 0 <= idx < count:
                    values[idx] = max(0, min(255, int(level)))
        reports = []
        prefix = 200
        for start in range(0, count, 7):
            chunk = values[start : start + 7]
            report = bytearray(9)
            report[0] = 0x00
            report[1] = prefix
            for idx, level in enumerate(chunk, start=2):
                report[idx] = int(level) & 0xFF
            reports.append(bytes(report))
            prefix += 1
        return reports

    def _send_pinscape_reports(self, reports, selected_device=None):
        selected = selected_device or self.pinscape_device_combo.currentData()
        if not selected and self.pinscape_detected_devices:
            selected = self.pinscape_detected_devices[0]
        if not selected:
            raise RuntimeError("No Pinscape device selected. Click Detect first.")

        if sys.platform.startswith("linux"):
            hidraw_error = None
            try:
                hidraw_path = self._open_selected_pinscape_hidraw(selected_device=selected)
                fd = os.open(hidraw_path, os.O_RDWR)
                try:
                    for report in reports:
                        payload = bytes(report or b"")
                        if not payload:
                            continue
                        wrote = os.write(fd, payload)
                        if wrote != len(payload):
                            raise RuntimeError(
                                f"Short hidraw write to {hidraw_path}: wrote {wrote} of {len(payload)} bytes."
                            )
                    return
                finally:
                    os.close(fd)
            except Exception as e:
                hidraw_error = e

        iokit_error = None
        if sys.platform == "darwin":
            try:
                self._try_send_ledwiz_state_mask_iokit(reports, selected_device=selected)
                return
            except Exception as e:
                iokit_error = e

        dev = None
        claimed_interfaces = []
        last_error = None
        sent_any = False
        try:
            dev, claimed_interfaces = self._open_selected_ledwiz_usb(selected_device=selected)
            for report in reports:
                report_sent = False
                for w_value in (0x0200, 0x0300):
                    try:
                        dev.ctrl_transfer(0x21, 0x09, w_value, 0, report, timeout=700)
                        sent_any = True
                        report_sent = True
                        break
                    except Exception as e:
                        last_error = e
                if report_sent:
                    continue
                with contextlib.suppress(Exception):
                    cfg = dev.get_active_configuration()
                    for intf in cfg:
                        for ep in intf:
                            if usb_util is None:
                                continue
                            if usb_util.endpoint_direction(ep.bEndpointAddress) == usb_util.ENDPOINT_OUT:
                                try:
                                    dev.write(ep.bEndpointAddress, report, timeout=700)
                                    sent_any = True
                                    report_sent = True
                                    break
                                except Exception as e:
                                    last_error = e
                        if report_sent:
                            break
        finally:
            if dev is not None and usb_util is not None:
                for intf_num, detached in claimed_interfaces:
                    with contextlib.suppress(Exception):
                        usb_util.release_interface(dev, intf_num)
                    if detached:
                        with contextlib.suppress(Exception):
                            dev.attach_kernel_driver(intf_num)
                with contextlib.suppress(Exception):
                    usb_util.dispose_resources(dev)

        if sent_any:
            return
        if sys.platform.startswith("linux") and hidraw_error is not None:
            raise RuntimeError(f"Linux hidraw write failed ({hidraw_error}); USB fallback failed ({last_error})")
        if iokit_error is not None:
            raise RuntimeError(f"IOHID write failed ({iokit_error}); libusb fallback failed ({last_error})")
        raise RuntimeError(f"Could not send Pinscape output report: {last_error}")

    def _send_pinscape_port_state(self, port: int, state: int):
        p = max(1, min(128, int(port)))
        level = 255 if int(state) else 0
        reports = self._pinscape_reports_for_state({p: level}, total_ports=max(p, int(getattr(self, "pinscape_port_count_value", 32))))
        self._send_pinscape_reports(reports)

    def _test_pinscape_output_port(self, port: int):
        p = max(1, int(port))
        pulse_ms = int(self.pinscape_pulse_ms.value())
        try:
            self._send_pinscape_port_state(p, 1)
            self.log_queue.put(f"Pinscape test: port {p} ON")
            QTimer.singleShot(max(20, pulse_ms), lambda n=p: self._finish_pinscape_pulse(n))
        except Exception as e:
            self.log_queue.put(f"Pinscape test FAIL on port {p}: {e}")
            QMessageBox.warning(self, "Pinscape Output Test", f"Failed to pulse Pinscape port {p}.\n\n{e}")

    def _finish_pinscape_pulse(self, port: int):
        try:
            self._send_pinscape_port_state(port, 0)
            self.log_queue.put(f"Pinscape test: port {port} OFF")
        except Exception as e:
            self.log_queue.put(f"Pinscape pulse finish failed (port {port}): {e}")

    def _test_pinscape_all_outputs(self, on: bool):
        count = int(getattr(self, "pinscape_port_count_value", 32))
        level = 255 if on else 0
        try:
            mapping = {port: level for port in range(1, count + 1)}
            reports = self._pinscape_reports_for_state(mapping, total_ports=count)
            self._send_pinscape_reports(reports)
            self.log_queue.put(f"Pinscape: all {count} outputs set {'ON' if on else 'OFF'}.")
        except Exception as e:
            self.log_queue.put(f"Pinscape all-{'on' if on else 'off'} failed: {e}")
            QMessageBox.warning(
                self,
                "Pinscape Output Test",
                f"Failed to set all Pinscape outputs {'on' if on else 'off'}.\n\n{e}",
            )

    def _pinscape_js_ioctl_byte(self, fd: int, request: int):
        buf = array("B", [0])
        fcntl.ioctl(fd, request, buf, True)
        return int(buf[0])

    def _close_pinscape_joystick(self):
        if self.pinscape_js_fd is not None:
            with contextlib.suppress(Exception):
                os.close(self.pinscape_js_fd)
        if self.pinscape_event_fd is not None:
            with contextlib.suppress(Exception):
                os.close(self.pinscape_event_fd)
        self.pinscape_js_fd = None
        self.pinscape_js_path = ""
        self.pinscape_event_fd = None
        self.pinscape_event_path = ""
        self.pinscape_js_axes = 0
        self.pinscape_js_buttons = 0
        self.pinscape_js_axis_values = []
        self.pinscape_js_button_values = []
        self.pinscape_event_button_map = {}
        self.pinscape_input_debug_events_left = 0
        self.pinscape_plunger_axis_min = 0
        self.pinscape_plunger_axis_max = 0
        self.pinscape_plunger_rest_value = None
        self.pinscape_plunger_max_delta = 0

    def _clear_pinscape_button_rows(self):
        if not hasattr(self, "pinscape_buttons_layout"):
            return
        while self.pinscape_buttons_layout.count():
            item = self.pinscape_buttons_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.pinscape_button_widgets = []
        self.pinscape_button_label_combos = []

    def _close_pinscape_input_scan(self):
        self.pinscape_scan_timer.stop()
        for fd in self.pinscape_scan_fds:
            with contextlib.suppress(Exception):
                os.close(fd)
        self.pinscape_scan_fds = []
        self.pinscape_scan_paths = {}
        self.pinscape_scan_failures = []
        if hasattr(self, "pinscape_input_scan_btn"):
            self.pinscape_input_scan_btn.setText("Input Scan")

    def _start_pinscape_input_scan(self):
        self._close_pinscape_input_scan()
        opened = 0
        failed = 0
        for dev in self._collect_linux_event_devices():
            path = (dev.get("path", "") or "").strip()
            if not path or not os.path.exists(path):
                continue
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            except Exception as e:
                failed += 1
                if len(self.pinscape_scan_failures) < 8:
                    self.pinscape_scan_failures.append(f"{path}: {e}")
                continue
            self.pinscape_scan_fds.append(fd)
            self.pinscape_scan_paths[fd] = path
            opened += 1
        if opened <= 0:
            raise RuntimeError("No Linux event devices could be opened for scan.")
        self.pinscape_scan_timer.start(30)
        if hasattr(self, "pinscape_input_scan_btn"):
            self.pinscape_input_scan_btn.setText("Stop Scan")
        self.log_queue.put(
            f"Pinscape input scan started on {opened} event device(s)"
            + (f", {failed} skipped." if failed else ".")
            + " Press a cabinet button."
        )
        for line in self.pinscape_scan_failures:
            self.log_queue.put(f"Pinscape input scan skip: {line}")

    def _toggle_pinscape_input_scan(self):
        if self.pinscape_scan_timer.isActive():
            self._close_pinscape_input_scan()
            self.log_queue.put("Pinscape input scan stopped.")
            return
        try:
            self._start_pinscape_input_scan()
        except Exception as e:
            self.log_queue.put(f"Pinscape input scan failed to start: {e}")
            QMessageBox.warning(self, "Pinscape Input Scan", f"Failed to start Pinscape input scan.\n\n{e}")

    def _poll_pinscape_input_scan(self):
        event_struct = struct.Struct("@llHHi")
        found = False
        for fd in list(self.pinscape_scan_fds):
            while True:
                try:
                    data = os.read(fd, event_struct.size)
                except BlockingIOError:
                    break
                except Exception:
                    with contextlib.suppress(Exception):
                        os.close(fd)
                    self.pinscape_scan_fds = [x for x in self.pinscape_scan_fds if x != fd]
                    self.pinscape_scan_paths.pop(fd, None)
                    break
                if not data or len(data) < event_struct.size:
                    break
                _sec, _usec, ev_type, code, value = event_struct.unpack(data[: event_struct.size])
                ev_type = int(ev_type)
                code = int(code)
                value = int(value)
                if ev_type == 0x01 and value != 0:
                    path = self.pinscape_scan_paths.get(fd, "(unknown)")
                    self.log_queue.put(f"Pinscape input scan HIT: {path} EV_KEY code={code} value={value}")
                    found = True
                    break
            if found:
                break
        if found:
            self._close_pinscape_input_scan()

    def _build_pinscape_button_rows(self):
        self._clear_pinscape_button_rows()
        count = max(0, int(self.pinscape_js_buttons))
        if count <= 0:
            lbl = QLabel("No joystick buttons reported.")
            lbl.setStyleSheet("color:#9aa4b2;")
            self.pinscape_buttons_layout.addWidget(lbl)
            self.pinscape_button_widgets = []
            self._refresh_pinscape_input_legend()
            return
        widgets = []
        self.pinscape_button_label_combos = []
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        columns = 2
        for idx in range(count):
            row_wrap = QWidget()
            row = QVBoxLayout(row_wrap)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(3)
            lbl = QLabel(f"Button {idx + 1}: OFF")
            lbl.setStyleSheet("padding:4px 6px;border:1px solid #3b424d;border-radius:4px;color:#9aa4b2;")
            lbl.setMinimumWidth(0)
            lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            row.addWidget(lbl)
            combo = self._make_pinscape_role_combo(self.pinscape_input_assignments.get(idx + 1, ""), output_mode=False)
            combo.setMinimumWidth(0)
            combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            combo.currentTextChanged.connect(lambda text, n=idx + 1: self._set_pinscape_input_assignment(n, text))
            row.addWidget(combo)
            widgets.append(lbl)
            self.pinscape_button_label_combos.append(combo)
            grid.addWidget(row_wrap, idx // columns, idx % columns)
        self.pinscape_buttons_layout.addLayout(grid)
        self.pinscape_button_widgets = widgets
        self.pinscape_buttons_layout.addStretch(1)
        self._refresh_pinscape_input_legend()

    def _refresh_pinscape_input_preview_from_selected_device(self):
        if self.pinscape_input_timer.isActive():
            return
        buttons = 0
        axes = 0
        try:
            fd, _path, axes, buttons = self._open_selected_pinscape_joystick()
            with contextlib.suppress(Exception):
                os.close(fd)
        except Exception:
            buttons = 0
            axes = 0
        self.pinscape_js_axes = int(axes or 0)
        preview_count = int(buttons or 0)
        if preview_count <= 0:
            preview_count = max(int(self.pinscape_js_buttons or 0), 24)
        self.pinscape_js_buttons = preview_count
        self.pinscape_js_button_values = [0] * self.pinscape_js_buttons
        self._build_pinscape_button_rows()
        self._refresh_pinscape_input_display()
        if hasattr(self, "pinscape_input_status"):
            self.pinscape_input_status.setText("Ready")

    def _make_pinscape_role_combo(self, current_text: str, output_mode: bool):
        combo = QComboBox()
        combo.addItems(PINSCAPE_OUTPUT_CHOICES if output_mode else PINSCAPE_ROLE_CHOICES)
        combo.setMinimumWidth(170)
        idx = combo.findText((current_text or "").strip())
        combo.setCurrentIndex(idx if idx >= 0 else 0)
        return combo

    def _set_pinscape_input_assignment(self, button_num: int, text: str):
        value = (text or "").strip()
        if value:
            self.pinscape_input_assignments[int(button_num)] = value
        else:
            self.pinscape_input_assignments.pop(int(button_num), None)
        self._refresh_pinscape_input_legend()

    def _set_pinscape_output_assignment(self, port_num: int, text: str):
        value = (text or "").strip()
        if value:
            self.pinscape_output_assignments[int(port_num)] = value
        else:
            self.pinscape_output_assignments.pop(int(port_num), None)
        self._refresh_pinscape_output_legend()

    def _refresh_pinscape_input_legend(self):
        if not hasattr(self, "pinscape_input_legend"):
            return
        if not self.pinscape_input_assignments:
            self.pinscape_input_legend.setPlainText("Input Assignments\n\n(no labels set)")
            return
        lines = ["Input Assignments", ""]
        for button_num in sorted(self.pinscape_input_assignments):
            lines.append(f"Button {button_num}: {self.pinscape_input_assignments[button_num]}")
        self.pinscape_input_legend.setPlainText("\n".join(lines))

    def _refresh_pinscape_output_legend(self):
        if not hasattr(self, "pinscape_output_legend"):
            return
        if not self.pinscape_output_assignments:
            self.pinscape_output_legend.setPlainText("Output Assignments\n\n(no labels set)")
            return
        lines = ["Output Assignments", ""]
        for port_num in sorted(self.pinscape_output_assignments):
            lines.append(f"Port {port_num}: {self.pinscape_output_assignments[port_num]}")
        self.pinscape_output_legend.setPlainText("\n".join(lines))

    def _apply_pinscape_prefill_info(self, info: dict, source_path: str = ""):
        if not isinstance(info, dict):
            return
        self.pinscape_input_assignments = dict(info.get("input_assignments", {}) or {})
        self.pinscape_output_assignments = dict(info.get("output_assignments", {}) or {})
        self.pinscape_port_count_value = max(1, min(128, int(info.get("port_count", getattr(self, "pinscape_port_count_value", 128)) or 128)))
        button_count = max(1, min(128, int(info.get("button_count", self.pinscape_js_buttons or 24) or 24)))
        self.pinscape_js_buttons = button_count
        self.pinscape_js_button_values = [0] * button_count
        self._build_pinscape_button_rows()
        self._refresh_pinscape_port_buttons()
        self._refresh_pinscape_input_legend()
        self._refresh_pinscape_output_legend()
        if hasattr(self, "pinscape_config_summary"):
            self.pinscape_config_summary.setText(self._format_pinscape_config_summary(info, source_path))

    def _find_latest_local_pinscape_psconfig(self):
        roots = [
            Path("/home/mf/Desktop/PinscapeConfigTool"),
            ROOT,
        ]
        candidates = []
        for base in roots:
            if not base.exists():
                continue
            with contextlib.suppress(Exception):
                candidates.extend(base.glob("*.psconfig"))
        files = [p for p in candidates if p.is_file()]
        if not files:
            return None
        def score(path: Path):
            try:
                info = self._parse_pinscape_psconfig(path.read_text(encoding="utf-8"))
                mapped_outputs = len(info.get("output_assignments", {}) or {})
                mapped_inputs = len(info.get("input_assignments", {}) or {})
            except Exception:
                mapped_outputs = 0
                mapped_inputs = 0
            # Prefer files with meaningful mappings over merely newer files.
            return (mapped_outputs, mapped_inputs, path.stat().st_mtime)
        return max(files, key=score)

    def _current_pinscape_psconfig_template_path(self):
        saved = getattr(self, "pinscape_last_psconfig_path", "")
        if saved:
            path = Path(saved)
            if path.exists() and path.is_file():
                return path
        return self._find_latest_local_pinscape_psconfig()

    def _pinscape_role_to_binding(self, role: str):
        normalized = str(role or "").strip().lower()
        mapping = {
            "coin": (2, 34),
            "enter": (2, 40),
            "exit": (2, 41),
            "fire": (2, 44),
            "left flipper": (2, 225),
            "left magna save": (2, 224),
            "right flipper": (2, 229),
            "right magna save": (2, 228),
            "select": (2, 77),
            "start": (2, 30),
        }
        return mapping.get(normalized, (0, 0))

    def _pinscape_output_choice_to_desc(self, choice: str):
        normalized = re.sub(r"\s+", " ", str(choice or "").strip()).lower()
        return {
            "": "",
            "back center": "Back center",
            "back left": "Back left",
            "back right": "Back right",
            "beacon": "beacon",
            "center led blue": "Center Led Blue",
            "center led green": "Center Led Green",
            "center led red": "Center Led Red",
            "chime 1": "chime 1",
            "chime 2": "chime 2",
            "chime 3": "chime 3",
            "fan": "fan",
            "gear motor": "gear",
            "knocker": "knocker",
            "left flipper": "left flipper",
            "left led blue": "Left Led Blue",
            "left led green": "Left Led Green",
            "left led red": "Left Led Red",
            "left magna save": "left magna save",
            "left slingshot": "left sling",
            "middle center": "mid center",
            "middle left": "mid left",
            "middle right": "mid right",
            "out left led blue": "Out Left Led Blue",
            "out left led green": "Out Left Led Green",
            "out left led red": "Out Left Led Red",
            "out right led blue": "Out Right Led Blue",
            "out right led green": "Out Right Led Green",
            "out right led red": "Out Right Led Red",
            "right flipper": "right flipper",
            "right led blue": "Right Led Blue",
            "right led green": "Right Led Green",
            "right led red": "Right Led Red",
            "right magna save": "right magna save",
            "right slingshot": "right sling",
            "shaker motor": "shaker",
            "strobe/flasher": "strobe/flasher",
        }.get(normalized, str(choice or "").strip())

    def _render_pinscape_psconfig(self, template_text: str):
        text = str(template_text or "")
        button_lines = {
            int(m.group(1)): [int(x) for x in m.group(2).strip().split()]
            for m in re.finditer(r"^254\[(\d+)\]:\s*([0-9 ]+)\s*$", text, re.MULTILINE)
        }
        output_lines = {
            int(m.group(1)): [int(x) for x in m.group(2).strip().split()]
            for m in re.finditer(r"^255\[(\d+)\]:\s*([0-9 ]+)\s*$", text, re.MULTILINE)
        }

        night_button = 0
        for button_num, role in sorted(self.pinscape_input_assignments.items()):
            if str(role or "").strip() == "Night Mode":
                night_button = int(button_num)
                break

        def replace_button_line(match):
            idx = int(match.group(1))
            existing = button_lines.get(idx, [255, 0, 0, 0, 0])
            pin = int(existing[0]) if len(existing) > 0 else 255
            flags = int(existing[3]) if len(existing) > 3 else 0
            ir_cmd = int(existing[4]) if len(existing) > 4 else 0
            role = str(self.pinscape_input_assignments.get(idx, "") or "").strip()
            if role == "Night Mode":
                keytype, keycode = 0, 0
            else:
                keytype, keycode = self._pinscape_role_to_binding(role)
            return f"254[{idx}]: {pin} {keytype} {keycode} {flags} {ir_cmd}"

        text = re.sub(r"^254\[(\d+)\]:\s*[0-9 ]+\s*$", replace_button_line, text, flags=re.MULTILINE)

        night_match = re.search(r"^15:\s+([0-9 ]+)\s*$", text, re.MULTILINE)
        if night_match:
            vals = [int(x) for x in night_match.group(1).strip().split()]
            while len(vals) < 6:
                vals.append(0)
            vals[0] = int(night_button)
            text = re.sub(r"^15:\s+[0-9 ]+\s*$", "15: " + " ".join(str(v) for v in vals[:6]), text, flags=re.MULTILINE)

        xconfig_match = re.search(r"^###XCONFIG=(.+)$", text, re.MULTILINE)
        if xconfig_match:
            xconfig = {}
            with contextlib.suppress(Exception):
                xconfig = json.loads(xconfig_match.group(1).strip())
            if not isinstance(xconfig, dict):
                xconfig = {}
            outputs = xconfig.get("outputs")
            if not isinstance(outputs, dict):
                outputs = {}
                xconfig["outputs"] = outputs
            port_limit = max(
                int(getattr(self, "pinscape_port_count_value", 0) or 0),
                max(output_lines.keys(), default=0),
                max((int(k) for k in self.pinscape_output_assignments.keys()), default=0),
            )
            for port in range(1, max(1, port_limit) + 1):
                entry = outputs.get(str(port))
                if not isinstance(entry, dict):
                    entry = {}
                entry["desc"] = self._pinscape_output_choice_to_desc(self.pinscape_output_assignments.get(port, ""))
                outputs[str(port)] = entry
            text = re.sub(
                r"^###XCONFIG=.+$",
                "###XCONFIG=" + json.dumps(xconfig, separators=(",", ":"), ensure_ascii=False),
                text,
                flags=re.MULTILINE,
            )
        return text

    def _pinscape_reports_from_psconfig(self, text: str):
        reports = []
        for raw_line in str(text or "").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or line.startswith("###"):
                continue
            m_arr = re.match(r"^(\d+)\[(\d+)\]:\s*([0-9 ]+)\s*$", line)
            if m_arr:
                var_id = int(m_arr.group(1))
                arr_idx = int(m_arr.group(2))
                vals = [int(x) for x in m_arr.group(3).split() if x.strip()]
                while len(vals) < 5:
                    vals.append(0)
                vals = vals[:5]
                reports.append(bytes([0x00, 66, var_id & 0xFF, arr_idx & 0xFF] + [v & 0xFF for v in vals]))
                continue
            m_scalar = re.match(r"^(\d+):\s*([0-9 ]+)\s*$", line)
            if m_scalar:
                var_id = int(m_scalar.group(1))
                vals = [int(x) for x in m_scalar.group(2).split() if x.strip()]
                while len(vals) < 6:
                    vals.append(0)
                vals = vals[:6]
                reports.append(bytes([0x00, 66, var_id & 0xFF] + [v & 0xFF for v in vals]))
        return reports

    def _send_pinscape_control_report(self, report: bytes, selected_device=None):
        payload = bytes(report or b"")
        if len(payload) != 9:
            raise RuntimeError(f"Pinscape control report must be 9 bytes, got {len(payload)}.")
        self._send_pinscape_reports([payload], selected_device=selected_device)

    def _advance_pinscape_binding_prompt(self):
        if not hasattr(self, "pinscape_bind_status"):
            return
        if not self.pinscape_binding_active:
            self.pinscape_bind_status.setText("Binding: off")
            self.pinscape_bind_status.setStyleSheet("color:#9aa4b2;")
            return
        if self.pinscape_binding_index >= len(self.pinscape_binding_roles):
            self.pinscape_bind_status.setText("Binding complete.")
            self.pinscape_bind_status.setStyleSheet("color:#22c55e;font-weight:700;")
            return
        role = self.pinscape_binding_roles[self.pinscape_binding_index]
        self.pinscape_bind_status.setText(f"Binding: press the physical button for {role}.")
        self.pinscape_bind_status.setStyleSheet("color:#fbbf24;font-weight:700;")

    def _stop_pinscape_button_binding_walkthrough(self, completed: bool = False):
        self.pinscape_binding_active = False
        self.pinscape_binding_index = 0
        self.pinscape_binding_roles = []
        if hasattr(self, "pinscape_bind_btn"):
            self.pinscape_bind_btn.setText("Bind Buttons")
        if hasattr(self, "pinscape_bind_status"):
            if completed:
                self.pinscape_bind_status.setText("Binding complete.")
                self.pinscape_bind_status.setStyleSheet("color:#22c55e;font-weight:700;")
            else:
                self.pinscape_bind_status.setText("Binding: off")
                self.pinscape_bind_status.setStyleSheet("color:#9aa4b2;")

    def _start_pinscape_button_binding_walkthrough(self):
        if self.pinscape_binding_active:
            self._stop_pinscape_button_binding_walkthrough(completed=False)
            return
        if not self.pinscape_input_timer.isActive():
            try:
                self._start_pinscape_input_test()
            except Exception as e:
                QMessageBox.warning(self, "Bind Buttons", f"Failed to start Pinscape input test.\n\n{e}")
                return
        self.pinscape_binding_roles = [role for role in PINSCAPE_ROLE_CHOICES if role]
        self.pinscape_binding_index = 0
        self.pinscape_binding_active = True
        if hasattr(self, "pinscape_bind_btn"):
            self.pinscape_bind_btn.setText("Stop Binding")
        self._advance_pinscape_binding_prompt()

    def _capture_pinscape_binding_press(self, prev_states):
        if not self.pinscape_binding_active:
            return
        current = list(self.pinscape_js_button_values or [])
        limit = min(len(prev_states or []), len(current))
        hit_idx = -1
        for idx in range(limit):
            if not int(prev_states[idx]) and int(current[idx]):
                hit_idx = idx
                break
        if hit_idx < 0 and len(current) > len(prev_states or []):
            for idx in range(len(prev_states or []), len(current)):
                if int(current[idx]):
                    hit_idx = idx
                    break
        if hit_idx < 0 or self.pinscape_binding_index >= len(self.pinscape_binding_roles):
            return
        role = self.pinscape_binding_roles[self.pinscape_binding_index]
        button_num = hit_idx + 1
        for existing_button, existing_role in list(self.pinscape_input_assignments.items()):
            if existing_role == role and int(existing_button) != button_num:
                self.pinscape_input_assignments.pop(int(existing_button), None)
        self.pinscape_input_assignments[button_num] = role
        if 0 <= hit_idx < len(getattr(self, "pinscape_button_label_combos", [])):
            combo = self.pinscape_button_label_combos[hit_idx]
            block = combo.blockSignals(True)
            combo.setCurrentText(role)
            combo.blockSignals(block)
        self._refresh_pinscape_input_legend()
        self.log_queue.put(f"Pinscape binding: Button {button_num} -> {role}")
        self.pinscape_binding_index += 1
        if self.pinscape_binding_index >= len(self.pinscape_binding_roles):
            self._stop_pinscape_button_binding_walkthrough(completed=True)
        else:
            self._advance_pinscape_binding_prompt()

    def _pinscape_mapping_config_payload(self):
        return {
            "version": 1,
            "port_count": int(getattr(self, "pinscape_port_count_value", 32)),
            "pulse_ms": int(self.pinscape_pulse_ms.value()) if hasattr(self, "pinscape_pulse_ms") else 250,
            "input_assignments": {str(k): v for k, v in sorted(self.pinscape_input_assignments.items()) if str(v).strip()},
            "output_assignments": {str(k): v for k, v in sorted(self.pinscape_output_assignments.items()) if str(v).strip()},
        }

    def _pinscape_output_desc_to_choice(self, text: str):
        raw = str(text or "").strip()
        if not raw:
            return ""
        normalized = re.sub(r"\s+", " ", raw).strip().lower()
        alias_map = {
            "back center": "Back Center",
            "back left": "Back Left",
            "back right": "Back Right",
            "beacon": "Beacon",
            "center led blue": "Center Led Blue",
            "center led green": "Center Led Green",
            "center led red": "Center Led Red",
            "chime 1": "Chime 1",
            "chime 2": "Chime 2",
            "chime 3": "Chime 3",
            "fan": "Fan",
            "gear": "Gear Motor",
            "gear motor": "Gear Motor",
            "knocker": "Knocker",
            "left flipper": "Left Flipper",
            "left led blue": "Left Led Blue",
            "left led green": "Left Led Green",
            "left led red": "Left Led Red",
            "left magna save": "Left Magna Save",
            "left sling": "Left Slingshot",
            "left slingshot": "Left Slingshot",
            "middle center": "Middle Center",
            "middle left": "Middle Left",
            "middle right": "Middle Right",
            "mid center": "Middle Center",
            "mid left": "Middle Left",
            "mid right": "Middle Right",
            "out left led blue": "Out Left Led Blue",
            "out left led green": "Out Left Led Green",
            "out left led red": "Out Left Led Red",
            "out right led blue": "Out Right Led Blue",
            "out right led green": "Out Right Led Green",
            "out right led red": "Out Right Led Red",
            "right flipper": "Right Flipper",
            "right led blue": "Right Led Blue",
            "right led green": "Right Led Green",
            "right led red": "Right Led Red",
            "right magna save": "Right Magna Save",
            "right sling": "Right Slingshot",
            "right slingshot": "Right Slingshot",
            "shaker": "Shaker Motor",
            "shaker motor": "Shaker Motor",
            "strobe": "Strobe/Flasher",
            "strobe/flasher": "Strobe/Flasher",
            "flasher": "Strobe/Flasher",
        }
        choice = alias_map.get(normalized, raw.title())
        return choice if choice in PINSCAPE_OUTPUT_CHOICES else ""

    def _pico_action_id_to_pinscape_role(self, action_id: str):
        return {
            "coin": "Coin",
            "left_flipper": "Left Flipper",
            "left_magna": "Left Magna Save",
            "plunger": "Enter",
            "quit": "Exit",
            "right_flipper": "Right Flipper",
            "right_magna": "Right Magna Save",
            "rom_menu": "Select",
            "start": "Start",
        }.get(str(action_id or "").strip(), "")

    def _pinscape_keycode_to_pico_key_names(self, keytype: int, keycode: int):
        keytype = int(keytype or 0)
        keycode = int(keycode or 0)
        if keytype != 2:
            return []
        names = {
            30: ["1"],
            31: ["2"],
            34: ["5"],
            35: ["6"],
            40: ["enter"],
            41: ["escape"],
            44: ["space"],
            77: ["7"],
            224: ["left ctrl", "left control"],
            225: ["left shift"],
            228: ["right ctrl", "right control"],
            229: ["right shift"],
        }.get(keycode, [])
        return [self._normalize_pico_key_name(name) for name in names]

    def _pinscape_button_binding_to_role(self, keytype: int, keycode: int):
        pico_keys = set(self._pinscape_keycode_to_pico_key_names(keytype, keycode))
        if pico_keys:
            for action_id, _label, key_default in self._pico_default_action_specs():
                if self._normalize_pico_key_name(key_default) not in pico_keys:
                    continue
                role = self._pico_action_id_to_pinscape_role(action_id)
                if role:
                    return role
        if int(keytype or 0) == 2 and int(keycode or 0) == 44:
            return "Fire"
        return ""

    def _parse_pinscape_psconfig(self, text: str):
        info = {
            "cpu_id": "",
            "opensda_id": "",
            "pinscape_id": "",
            "date_text": "",
            "night_mode_button": 0,
            "night_mode_output": 0,
            "night_mode_flags": 0,
            "button_count": 0,
            "port_count": 0,
            "input_assignments": {},
            "output_assignments": {},
        }

        cpu_match = re.search(r"^# CPU ID\s+([^,]+),\s+OpenSDA ID\s+(.+?)\s*$", text, re.MULTILINE)
        if cpu_match:
            info["cpu_id"] = cpu_match.group(1).strip()
            info["opensda_id"] = cpu_match.group(2).strip()
        date_match = re.search(r"^# ([A-Za-z]+,\s+[A-Za-z]+\s+\d{1,2},\s+\d{4}.+)$", text, re.MULTILINE)
        if date_match:
            info["date_text"] = date_match.group(1).strip()
        pinscape_id_match = re.search(r"^2:\s+(\d+)\b", text, re.MULTILINE)
        if pinscape_id_match:
            info["pinscape_id"] = pinscape_id_match.group(1).strip()
        night_mode_match = re.search(r"^15:\s+(\d+)\s+(\d+)\s+(\d+)\b", text, re.MULTILINE)
        if night_mode_match:
            info["night_mode_button"] = int(night_mode_match.group(1))
            info["night_mode_flags"] = int(night_mode_match.group(2))
            info["night_mode_output"] = int(night_mode_match.group(3))

        xconfig_match = re.search(r"^###XCONFIG=(.+)$", text, re.MULTILINE)
        xconfig = {}
        if xconfig_match:
            with contextlib.suppress(Exception):
                xconfig = json.loads(xconfig_match.group(1).strip())
        xoutputs = dict(xconfig.get("outputs", {}) or {})

        for match in re.finditer(r"^254\[(\d+)\]:\s+(\d+)\s+(\d+)\s+(\d+)", text, re.MULTILINE):
            button_num = int(match.group(1))
            keytype = int(match.group(3))
            keycode = int(match.group(4))
            info["button_count"] = max(info["button_count"], button_num)
            role = self._pinscape_button_binding_to_role(keytype, keycode)
            if role:
                info["input_assignments"][button_num] = role

        if info["night_mode_button"] > 0:
            info["button_count"] = max(info["button_count"], int(info["night_mode_button"]))
            info["input_assignments"][int(info["night_mode_button"])] = "Night Mode"

        for match in re.finditer(r"^255\[(\d+)\]:\s+(\d+)\s+(\d+)\s+(\d+)", text, re.MULTILINE):
            port_num = int(match.group(1))
            port_type = int(match.group(2))
            info["port_count"] = max(info["port_count"], port_num)
            desc = ""
            xentry = xoutputs.get(str(port_num), {})
            if isinstance(xentry, dict):
                desc = str(xentry.get("desc", "")).strip()
            if not desc and port_type == 0:
                continue
            choice = self._pinscape_output_desc_to_choice(desc)
            if choice:
                info["output_assignments"][port_num] = choice

        if info["night_mode_output"] > 0:
            info["port_count"] = max(info["port_count"], int(info["night_mode_output"]))

        return info

    def _format_pinscape_config_summary(self, info: dict, source_path: str = ""):
        if not info:
            return "Config: (none loaded)"
        parts = []
        if source_path:
            parts.append(f"Loaded: {Path(source_path).name}")
        if info.get("cpu_id"):
            parts.append(f"CPU ID {info['cpu_id']}")
        if info.get("opensda_id"):
            parts.append(f"OpenSDA {info['opensda_id']}")
        if info.get("pinscape_id"):
            parts.append(f"Pinscape ID {info['pinscape_id']}")
        button_count = int(info.get("button_count", 0) or 0)
        port_count = int(info.get("port_count", 0) or 0)
        if button_count > 0:
            parts.append(f"Buttons {button_count}")
        if port_count > 0:
            parts.append(f"Outputs {port_count}")
        night_button = int(info.get("night_mode_button", 0) or 0)
        night_output = int(info.get("night_mode_output", 0) or 0)
        if night_button > 0 or night_output > 0:
            parts.append(f"Night Mode B{night_button or '-'} / O{night_output or '-'}")
        return " | ".join(parts) if parts else "Config: (none loaded)"

    def _save_pinscape_mapping_config(self):
        try:
            template_path = self._current_pinscape_psconfig_template_path()
            if template_path is None:
                raise RuntimeError("No Pinscape .psconfig template was found. Load or place a .psconfig file first.")
            default_name = f"{template_path.stem} mapped.psconfig"
            path, _ = QFileDialog.getSaveFileName(
                self,
                "Save Pinscape Config",
                str(template_path.with_name(default_name)),
                "Pinscape Config Files (*.psconfig);;All Files (*)",
            )
            if not path:
                return
            rendered = self._render_pinscape_psconfig(template_path.read_text(encoding="utf-8"))
            out_path = Path(path)
            if out_path.suffix.lower() != ".psconfig":
                out_path = out_path.with_suffix(".psconfig")
            out_path.write_text(rendered if rendered.endswith("\n") else rendered + "\n", encoding="utf-8")
            self.pinscape_last_psconfig_path = str(out_path)
            self.log_queue.put(f"Pinscape .psconfig saved: {out_path}")
        except Exception as e:
            QMessageBox.warning(self, "Save Pinscape Config", f"Failed to save Pinscape config.\n\n{e}")

    def _flash_pinscape_config_to_kl25z(self):
        selected = self.pinscape_device_combo.currentData()
        if not selected and getattr(self, "pinscape_detected_devices", None):
            selected = self.pinscape_detected_devices[0]
        if not selected:
            QMessageBox.information(self, "Flash to KL25Z", "Detect and select a Pinscape KL25Z first.")
            return
        template_path = self._current_pinscape_psconfig_template_path()
        if template_path is None:
            QMessageBox.warning(
                self,
                "Flash to KL25Z",
                "No .psconfig template was found. Load or save a Pinscape .psconfig first.",
            )
            return
        answer = QMessageBox.question(
            self,
            "Flash to KL25Z",
            "Flash the current Pinscape mappings to the selected KL25Z?\n\n"
            "Keep the Pinscape joystick/runtime USB port connected.\n"
            "Do not switch to the programming/OpenSDA port for config flashing.\n\n"
            "The board will save the new configuration to flash and reboot.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            rendered = self._render_pinscape_psconfig(template_path.read_text(encoding="utf-8"))
            reports = self._pinscape_reports_from_psconfig(rendered)
            if not reports:
                raise RuntimeError("The rendered .psconfig did not produce any config variable reports.")
            for idx, report in enumerate(reports, 1):
                self._send_pinscape_control_report(report, selected_device=selected)
                if idx <= 8 or idx == len(reports) or (idx % 32) == 0:
                    self.log_queue.put(f"Pinscape flash: sent config report {idx}/{len(reports)}")
                time.sleep(0.01)
            # 65/6 = save to flash; delay 1 second; flags 0 = reboot after save.
            self._send_pinscape_control_report(bytes([0x00, 65, 6, 1, 0, 0, 0, 0, 0]), selected_device=selected)
            self.log_queue.put(f"Pinscape flash: saved config to KL25Z and requested reboot ({len(reports)} reports).")
            QMessageBox.information(
                self,
                "Flash Successful",
                "Pinscape config sent to the KL25Z successfully.\n\n"
                "The board was told to save the config and reboot.\n\n"
                "Keep using the joystick/runtime USB port after the reboot.",
            )
        except Exception as e:
            self.log_queue.put(f"Pinscape flash failed: {e}")
            QMessageBox.warning(
                self,
                "Flash to KL25Z",
                "Failed to flash Pinscape config.\n\n"
                f"{e}\n\n"
                "Use the joystick/runtime USB port for config flashing.\n"
                "The programming/OpenSDA port is for firmware/update workflows, not config writes.",
            )

    def _flash_pinscape_firmware_prompt(self):
        QMessageBox.information(
            self,
            "Flash Firmware",
            "Pinscape firmware flashing is a separate workflow from config flashing.\n\n"
            "Use the KL25Z programming/OpenSDA USB port for firmware updates.\n\n"
            "I have not wired the Linux firmware-update path into this button yet. "
            "The next step is to implement the actual OpenSDA/programming-port flash path "
            "using the firmware file from the Pinscape release page.",
        )

    def _load_pinscape_mapping_config(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Load Pinscape Mapping Config",
            "",
            "Pinscape Config Files (*.psconfig *.json);;All Files (*)",
        )
        if not path:
            return
        try:
            raw_text = Path(path).read_text(encoding="utf-8")
            ext = Path(path).suffix.lower()
            if ext == ".psconfig":
                info = self._parse_pinscape_psconfig(raw_text)
                self._apply_pinscape_prefill_info(info, path)
                self.pinscape_last_psconfig_path = str(Path(path))
                self.log_queue.put(f"Pinscape .psconfig loaded: {path}")
            else:
                payload = json.loads(raw_text)
                if not isinstance(payload, dict):
                    raise RuntimeError("Config file must contain a JSON object.")
                port_count = int(payload.get("port_count", getattr(self, "pinscape_port_count_value", 32)))
                pulse_ms = int(payload.get("pulse_ms", self.pinscape_pulse_ms.value()))
                input_assignments = payload.get("input_assignments", {})
                output_assignments = payload.get("output_assignments", {})
                self.pinscape_input_assignments = {
                    int(k): str(v).strip()
                    for k, v in dict(input_assignments or {}).items()
                    if str(v).strip()
                }
                self.pinscape_output_assignments = {
                    int(k): str(v).strip()
                    for k, v in dict(output_assignments or {}).items()
                    if str(v).strip()
                }
                self.pinscape_port_count_value = max(1, min(128, port_count))
                if hasattr(self, "pinscape_pulse_ms"):
                    self.pinscape_pulse_ms.setValue(max(20, min(5000, pulse_ms)))
                if hasattr(self, "pinscape_config_summary"):
                    self.pinscape_config_summary.setText(f"Loaded tester mapping: {Path(path).name}")
                self.log_queue.put(f"Pinscape mapping config loaded: {path}")
            self._refresh_pinscape_input_legend()
            self._refresh_pinscape_output_legend()
        except Exception as e:
            QMessageBox.warning(self, "Load Pinscape Config", f"Failed to load Pinscape config.\n\n{e}")

    def _refresh_pinscape_input_display(self):
        if hasattr(self, "pinscape_axis_status"):
            if self.pinscape_js_axis_values:
                parts = [f"A{idx + 1}={int(val)}" for idx, val in enumerate(self.pinscape_js_axis_values[:8])]
                self.pinscape_axis_status.setText("Axes: " + ", ".join(parts))
            else:
                self.pinscape_axis_status.setText("Axes: (none)")
        for idx, lbl in enumerate(getattr(self, "pinscape_button_widgets", [])):
            state = 1 if idx < len(self.pinscape_js_button_values) and self.pinscape_js_button_values[idx] else 0
            lbl.setText(f"Button {idx + 1}: {'ON' if state else 'OFF'}")
            if state:
                lbl.setStyleSheet("padding:4px 8px;border:1px solid #16a34a;border-radius:4px;background:#14532d;color:#dcfce7;font-weight:700;")
            else:
                lbl.setStyleSheet("padding:4px 8px;border:1px solid #3b424d;border-radius:4px;color:#9aa4b2;")

        axis_idx = int(self.pinscape_plunger_axis_combo.currentData()) if hasattr(self, "pinscape_plunger_axis_combo") and self.pinscape_plunger_axis_combo.currentData() is not None else -1
        if 0 <= axis_idx < len(self.pinscape_js_axis_values):
            raw = int(self.pinscape_js_axis_values[axis_idx])
            if self.pinscape_plunger_axis_min == self.pinscape_plunger_axis_max:
                self.pinscape_plunger_axis_min = raw
                self.pinscape_plunger_axis_max = raw
            if self.pinscape_plunger_rest_value is None:
                self.pinscape_plunger_rest_value = raw
            self.pinscape_plunger_axis_min = min(int(self.pinscape_plunger_axis_min), raw)
            self.pinscape_plunger_axis_max = max(int(self.pinscape_plunger_axis_max), raw)
            lo = int(self.pinscape_plunger_axis_min)
            hi = int(self.pinscape_plunger_axis_max)
            if hi - lo >= 256:
                pct = int(round(((raw - lo) * 100.0) / max(1, hi - lo)))
            else:
                rest = int(self.pinscape_plunger_rest_value if self.pinscape_plunger_rest_value is not None else raw)
                delta = abs(raw - rest)
                self.pinscape_plunger_max_delta = max(int(self.pinscape_plunger_max_delta), delta)
                if self.pinscape_plunger_max_delta <= 0:
                    pct = 0
                else:
                    pct = int(round((delta * 100.0) / max(1, int(self.pinscape_plunger_max_delta))))
            pct = max(0, min(100, pct))
            self.pinscape_plunger_bar.setValue(pct)
            self.pinscape_plunger_value.setText(f"{pct}%")
        else:
            self.pinscape_plunger_bar.setValue(0)
            self.pinscape_plunger_value.setText("0%")

    def _open_selected_pinscape_joystick(self):
        if not sys.platform.startswith("linux"):
            raise RuntimeError("Pinscape button/plunger test currently supports Linux joystick devices only.")
        selected = self.pinscape_device_combo.currentData()
        if not selected and self.pinscape_detected_devices:
            selected = self.pinscape_detected_devices[0]
        if not selected:
            raise RuntimeError("No Pinscape device selected. Click Detect first.")
        path = (selected.get("joystick_path", "") or "").strip()
        if not path:
            path = self._match_linux_joystick_for_usb_device(selected)
        if not path or not os.path.exists(path):
            raise RuntimeError("No Linux joystick device matched the selected Pinscape controller.")
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        axes = self._pinscape_js_ioctl_byte(fd, 0x80016A11)
        buttons = self._pinscape_js_ioctl_byte(fd, 0x80016A12)
        return fd, path, axes, buttons

    def _open_selected_pinscape_event(self):
        if not sys.platform.startswith("linux"):
            raise RuntimeError("Pinscape button/plunger test currently supports Linux input devices only.")
        selected = self.pinscape_device_combo.currentData()
        if not selected and self.pinscape_detected_devices:
            selected = self.pinscape_detected_devices[0]
        if not selected:
            raise RuntimeError("No Pinscape device selected. Click Detect first.")
        path = (selected.get("event_path", "") or "").strip()
        if not path:
            path = self._match_linux_event_for_usb_device(selected)
        if not path or not os.path.exists(path):
            raise RuntimeError("No Linux event device matched the selected Pinscape controller.")
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        return fd, path

    def _start_pinscape_input_test(self):
        self._close_pinscape_joystick()
        js_error = None
        try:
            fd, path, axes, buttons = self._open_selected_pinscape_joystick()
        except Exception as e:
            fd, path, axes, buttons = None, "", 0, 0
            js_error = e
        event_error = None
        try:
            event_fd, event_path = self._open_selected_pinscape_event()
        except Exception as e:
            event_fd, event_path = None, ""
            event_error = e
        if fd is None and event_fd is None:
            details = js_error or event_error or RuntimeError("No Linux input interface matched the selected Pinscape controller.")
            raise RuntimeError(str(details))
        if js_error is not None:
            self.log_queue.put(f"Pinscape joystick open failed: {js_error}")
        if event_error is not None:
            self.log_queue.put(f"Pinscape event open failed: {event_error}")
        if fd is not None:
            self.log_queue.put(f"Pinscape joystick open OK: {path} ({axes} axes, {buttons} buttons)")
        if event_fd is not None:
            self.log_queue.put(f"Pinscape event open OK: {event_path}")

        self.pinscape_js_fd = fd
        self.pinscape_js_path = path
        self.pinscape_event_fd = event_fd
        self.pinscape_event_path = event_path
        self.pinscape_js_axes = int(axes or 0)
        self.pinscape_js_buttons = int(buttons or 0)
        self.pinscape_js_axis_values = [0] * self.pinscape_js_axes
        self.pinscape_js_button_values = [0] * self.pinscape_js_buttons
        self.pinscape_event_button_map = {}
        self.pinscape_input_debug_events_left = 12
        self.pinscape_plunger_axis_min = 0
        self.pinscape_plunger_axis_max = 0
        self.pinscape_plunger_rest_value = None
        self.pinscape_plunger_max_delta = 0
        self._build_pinscape_button_rows()
        self.pinscape_plunger_axis_combo.clear()
        for idx in range(self.pinscape_js_axes):
            label = f"Axis {idx + 1}"
            if idx == 2:
                label += " (default Z)"
            self.pinscape_plunger_axis_combo.addItem(label, idx)
        if self.pinscape_js_axes > 0:
            self.pinscape_plunger_axis_combo.setCurrentIndex(min(2, self.pinscape_js_axes - 1))
        self._refresh_pinscape_input_display()
        status_bits = []
        if path:
            status_bits.append(path)
        if event_path and event_path != path:
            status_bits.append(event_path)
        self.pinscape_input_status.setText(f"Running: {' + '.join(status_bits)}")
        self.pinscape_input_start_btn.setText("Stop Input Test")
        self.pinscape_input_timer.start(30)
        log_path = " + ".join(status_bits) if status_bits else "(unknown)"
        self.log_queue.put(f"Pinscape input test started on {log_path} ({self.pinscape_js_axes} axes, {self.pinscape_js_buttons} buttons).")

    def _stop_pinscape_input_test(self):
        self.pinscape_input_timer.stop()
        self._close_pinscape_joystick()
        self._clear_pinscape_button_rows()
        if hasattr(self, "pinscape_axis_status"):
            self.pinscape_axis_status.setText("Axes: (not running)")
        if hasattr(self, "pinscape_plunger_bar"):
            self.pinscape_plunger_bar.setValue(0)
        if hasattr(self, "pinscape_plunger_value"):
            self.pinscape_plunger_value.setText("0%")
        if hasattr(self, "pinscape_input_status"):
            self.pinscape_input_status.setText("Not running")
        if hasattr(self, "pinscape_input_start_btn"):
            self.pinscape_input_start_btn.setText("Start Input Test")
        self.log_queue.put("Pinscape input test stopped.")

    def _toggle_pinscape_input_test(self):
        if self.pinscape_input_timer.isActive():
            self._stop_pinscape_input_test()
            return
        try:
            self._start_pinscape_input_test()
        except Exception as e:
            self.log_queue.put(f"Pinscape input test failed to start: {e}")
            QMessageBox.warning(self, "Pinscape Input Test", f"Failed to start Pinscape input test.\n\n{e}")

    def _poll_pinscape_input_states(self):
        changed = False
        prev_button_states = list(self.pinscape_js_button_values or [])
        fd = self.pinscape_js_fd
        if fd is not None:
            while True:
                try:
                    data = os.read(fd, 8)
                except BlockingIOError:
                    break
                except Exception as e:
                    self.log_queue.put(f"Pinscape joystick read failed: {e}")
                    self._stop_pinscape_input_test()
                    return
                if not data or len(data) < 8:
                    break
                _ts, value, ev_type, number = struct.unpack("IhBB", data)
                raw_ev_type = int(ev_type)
                is_init = (raw_ev_type & 0x80) != 0
                ev_type = raw_ev_type & 0x7F
                idx = int(number)
                if not is_init and self.pinscape_input_debug_events_left > 0:
                    self.log_queue.put(f"Pinscape js event: type={ev_type} number={idx} value={int(value)}")
                    self.pinscape_input_debug_events_left -= 1
                if is_init:
                    continue
                if ev_type == 0x01:
                    if 0 <= idx < len(self.pinscape_js_button_values):
                        self.pinscape_js_button_values[idx] = 1 if int(value) else 0
                        changed = True
                elif ev_type == 0x02:
                    if 0 <= idx < len(self.pinscape_js_axis_values):
                        self.pinscape_js_axis_values[idx] = int(value)
                        changed = True

        event_fd = self.pinscape_event_fd
        if event_fd is not None:
            event_struct = struct.Struct("@llHHi")
            while True:
                try:
                    data = os.read(event_fd, event_struct.size)
                except BlockingIOError:
                    break
                except Exception as e:
                    self.log_queue.put(f"Pinscape event read failed: {e}")
                    self._stop_pinscape_input_test()
                    return
                if not data or len(data) < event_struct.size:
                    break
                _sec, _usec, ev_type, code, value = event_struct.unpack(data[: event_struct.size])
                ev_type = int(ev_type)
                code = int(code)
                value = int(value)
                if self.pinscape_input_debug_events_left > 0:
                    self.log_queue.put(f"Pinscape ev event: type={ev_type} code={code} value={value}")
                    self.pinscape_input_debug_events_left -= 1
                if ev_type == 0x01:
                    idx = self.pinscape_event_button_map.get(code)
                    if idx is None:
                        idx = len(self.pinscape_event_button_map)
                        self.pinscape_event_button_map[code] = idx
                    if idx >= len(self.pinscape_js_button_values):
                        self.pinscape_js_button_values.extend([0] * (idx + 1 - len(self.pinscape_js_button_values)))
                        self.pinscape_js_buttons = len(self.pinscape_js_button_values)
                        self._build_pinscape_button_rows()
                    self.pinscape_js_button_values[idx] = 1 if value else 0
                    changed = True
                elif ev_type == 0x03 and 0 <= code < max(8, len(self.pinscape_js_axis_values)):
                    if code >= len(self.pinscape_js_axis_values):
                        self.pinscape_js_axis_values.extend([0] * (code + 1 - len(self.pinscape_js_axis_values)))
                        self.pinscape_js_axes = len(self.pinscape_js_axis_values)
                        if hasattr(self, "pinscape_plunger_axis_combo") and self.pinscape_plunger_axis_combo.count() < self.pinscape_js_axes:
                            self.pinscape_plunger_axis_combo.clear()
                            for idx in range(self.pinscape_js_axes):
                                label = f"Axis {idx + 1}"
                                if idx == 2:
                                    label += " (default Z)"
                                self.pinscape_plunger_axis_combo.addItem(label, idx)
                    self.pinscape_js_axis_values[code] = value
                    changed = True
        if changed:
            self._refresh_pinscape_input_display()
            self._capture_pinscape_binding_press(prev_button_states)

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

    def _set_detect_status(self, label: QLabel, text: str, detected: bool):
        color = "#28c840" if detected else "#e14b4b"
        label.setText(text)
        label.setStyleSheet(f"color: {color}; font-weight: 700;")

    def _detect_wemos_port(self):
        devices = self._collect_wemos_usb_devices()
        port_details = self._collect_serial_port_details()
        matched_ports = []
        seen = set()
        for dev in devices:
            p = self._match_serial_port_for_device(dev, port_details)
            if p and p not in seen:
                seen.add(p)
                matched_ports.append(p)

        if not matched_ports:
            QMessageBox.information(self, "Detect Device", "No Wemos/ESP serial device detected.")
            self._set_detect_status(self.wemos_detect_status, "Not Detected", False)
            return

        chosen = self._best_serial_port(matched_ports)
        self.wemos_port.clear()
        self.wemos_port.addItems(matched_ports)
        self.wemos_port.setCurrentText(chosen)
        self.wemos_last_detected_port = chosen
        self._set_detect_status(self.wemos_detect_status, f"Detected: {chosen}", True)
        self.log_queue.put(f"Wemos detect: {chosen}")

    def _detect_teensy_port(self):
        devices = self._collect_teensy_usb_devices()
        port_details = self._collect_serial_port_details()
        matched_ports = []
        seen = set()
        for dev in devices:
            p = self._match_serial_port_for_device(dev, port_details)
            if p and p not in seen:
                seen.add(p)
                matched_ports.append(p)

        if not matched_ports:
            QMessageBox.information(self, "Detect Device", "No Teensy serial device detected.")
            self._set_detect_status(self.teensy_detect_status, "Not Detected", False)
            return

        chosen = self._best_serial_port(matched_ports)
        self.teensy_port.clear()
        self.teensy_port.addItems(matched_ports)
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

    def _create_wemos_udev_rule(self):
        try:
            port = self.wemos_port.currentText().strip() if hasattr(self, "wemos_port") else ""
            if not port:
                raise RuntimeError("Select or detect a Wemos serial port first.")
            self._create_udev_rule_for_serial_port(f"wemos-{Path(port).name}", port)
        except Exception as e:
            QMessageBox.warning(self, "Create Udev Rule", f"Failed to create Wemos udev rule.\n\n{e}")

    def _create_teensy_udev_rule(self):
        try:
            port = self.teensy_port.currentText().strip() if hasattr(self, "teensy_port") else ""
            if not port:
                raise RuntimeError("Select or detect a Teensy serial port first.")
            self._create_udev_rule_for_serial_port(f"teensy-{Path(port).name}", port)
        except Exception as e:
            QMessageBox.warning(self, "Create Udev Rule", f"Failed to create Teensy udev rule.\n\n{e}")

    def _create_ledwiz_udev_rule(self):
        try:
            dev = self.ledwiz_device_combo.currentData() if hasattr(self, "ledwiz_device_combo") else None
            self._create_udev_rule_for_usb_device("ledwiz", dev, hid=True)
        except Exception as e:
            QMessageBox.warning(self, "Create Udev Rule", f"Failed to create LEDWiz udev rule.\n\n{e}")

    def _create_pico_udev_rule(self):
        try:
            dev = self.pico_device_combo.currentData() if hasattr(self, "pico_device_combo") else None
            if isinstance(dev, dict):
                if self._usb_id_to_int(dev.get("vendor", ""), 0) > 0 and self._usb_id_to_int(dev.get("product", ""), 0) > 0:
                    self._create_udev_rule_for_usb_device("pico", dev, hid=True, tty=bool(dev.get("serial_port", "")))
                    return
                port = str(dev.get("serial_port", "") or "").strip()
                if port:
                    self._create_udev_rule_for_serial_port(f"pico-{Path(port).name}", port)
                    return
            raise RuntimeError("Detect and select a Pico device first.")
        except Exception as e:
            QMessageBox.warning(self, "Create Udev Rule", f"Failed to create Pico udev rule.\n\n{e}")

    def _create_pinscape_udev_rule(self):
        try:
            dev = self.pinscape_device_combo.currentData() if hasattr(self, "pinscape_device_combo") else None
            if not isinstance(dev, dict):
                raise RuntimeError("Detect and select a Pinscape device first.")

            runtime_rule = self._build_udev_rule_text(
                "pinscape-kl25z-runtime",
                vendor=self._usb_id_to_int(dev.get("vendor", ""), 0),
                product=self._usb_id_to_int(dev.get("product", ""), 0),
                serial=str(dev.get("serial", "") or "").strip(),
                subsystems=["usb", "hidraw"],
            )
            runtime_path, runtime_cmd = self._write_udev_rule_file(
                "pinscape-kl25z-runtime",
                runtime_rule,
                show_dialog=False,
            )

            answer = QMessageBox.information(
                self,
                "Create Pinscape Udev Rules",
                "Created the joystick/runtime rule.\n\n"
                "Now disconnect the joystick USB port, connect the KL25Z programming USB port, "
                "then click OK to create the programming-port rule.",
                QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Ok,
            )
            if answer != QMessageBox.StandardButton.Ok:
                self._copy_text_to_clipboard(runtime_cmd, "udev install command")
                QMessageBox.information(
                    self,
                    "Create Pinscape Udev Rules",
                    f"Joystick/runtime rule created:\n{runtime_path}\n\n"
                    f"Copied install command to clipboard:\n{runtime_cmd}",
                )
                return

            prog_ports = [p for p in serial_ports() if "/dev/ttyACM" in p]
            if not prog_ports:
                raise RuntimeError("No KL25Z programming serial port was detected after switching to programming USB.")
            prog_port = prog_ports[0]
            prog_detail = self._find_serial_port_detail(prog_port)
            if not prog_detail:
                raise RuntimeError(f"Programming port details were not found for {prog_port}.")
            prog_rule = self._build_udev_rule_text(
                "pinscape-kl25z-programming",
                vendor=int(prog_detail.get("vid", 0)),
                product=int(prog_detail.get("pid", 0)),
                serial=str(prog_detail.get("serial", "") or "").strip(),
                subsystems=["usb", "tty"],
            )
            prog_path, prog_cmd = self._write_udev_rule_file(
                "pinscape-kl25z-programming",
                prog_rule,
                show_dialog=False,
            )
            install_cmd = (
                f"sudo cp '{runtime_path}' /etc/udev/rules.d/ && "
                f"sudo cp '{prog_path}' /etc/udev/rules.d/ && "
                "sudo udevadm control --reload-rules && sudo udevadm trigger"
            )
            self._copy_text_to_clipboard(install_cmd, "udev install command")
            QMessageBox.information(
                self,
                "Create Pinscape Udev Rules",
                f"Created both Pinscape udev rules.\n\n"
                f"Joystick/runtime rule:\n{runtime_path}\n\n"
                f"Programming rule:\n{prog_path}\n"
                f"Detected programming port: {prog_port}\n\n"
                f"Copied install command to clipboard:\n{install_cmd}\n\n"
                "Now disconnect the programming USB port and reconnect the joystick USB port.",
            )
        except Exception as e:
            QMessageBox.warning(self, "Create Udev Rule", f"Failed to create Pinscape udev rule.\n\n{e}")

    def _create_arnoz_udev_rule(self):
        try:
            dev = self.arnoz_device_combo.currentData() if hasattr(self, "arnoz_device_combo") else None
            if isinstance(dev, dict):
                if self._usb_id_to_int(dev.get("vendor", ""), 0) > 0 and self._usb_id_to_int(dev.get("product", ""), 0) > 0:
                    self._create_udev_rule_for_usb_device("arnoz", dev, hid=str(dev.get("path", "")).startswith("/dev/hidraw"), tty=bool(dev.get("serial_port", "")))
                    return
                port = str(dev.get("serial_port", "") or "").strip()
                if port:
                    self._create_udev_rule_for_serial_port(f"arnoz-{Path(port).name}", port)
                    return
            raise RuntimeError("Detect and select an Arnoz device first.")
        except Exception as e:
            QMessageBox.warning(self, "Create Udev Rule", f"Failed to create Arnoz udev rule.\n\n{e}")

    def _create_sainsmart_udev_rule(self):
        try:
            vendor_token, product_token, serial_token = self._parse_sainsmart_serial_field()
            vendor = self._usb_id_to_int(vendor_token, 0x0403)
            product = self._usb_id_to_int(product_token, 0x6001)
            rule_text = self._build_udev_rule_text(
                "sainsmart",
                vendor=vendor,
                product=product,
                serial=serial_token,
                subsystems=["usb", "tty"],
            )
            self._write_udev_rule_file("sainsmart", rule_text)
        except Exception as e:
            QMessageBox.warning(self, "Create Udev Rule", f"Failed to create Sainsmart udev rule.\n\n{e}")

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
            "com_port_name": com_port_name,
            "com_port_dtr_enable": self.ctrl_dtr_enable.isChecked(),
            "com_port_timeout_ms": self.ctrl_timeout.value(),
            "com_port_baud_rate": self.ctrl_baud.value(),
            "com_port_open_wait_ms": self.ctrl_open_wait.value(),
            "com_port_handshake_start_wait_ms": self.ctrl_hs_start_wait.value(),
            "com_port_handshake_end_wait_ms": self.ctrl_hs_end_wait.value(),
            "send_per_ledstrip_length": self.ctrl_send_len.isChecked(),
            "use_compression": self.ctrl_use_compression.isChecked(),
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
        self.ctrl_port.setCurrentText(c.get("com_port_name", default_controller_port()))
        self.ctrl_dtr_enable.setChecked(bool(c.get("com_port_dtr_enable", True)))
        self.ctrl_timeout.setValue(int(c.get("com_port_timeout_ms", 300)))
        self.ctrl_baud.setValue(int(c.get("com_port_baud_rate", 2000000)))
        self.ctrl_open_wait.setValue(int(c.get("com_port_open_wait_ms", 300)))
        self.ctrl_hs_start_wait.setValue(int(c.get("com_port_handshake_start_wait_ms", 100)))
        self.ctrl_hs_end_wait.setValue(int(c.get("com_port_handshake_end_wait_ms", 100)))
        self.ctrl_send_len.setChecked(bool(c.get("send_per_ledstrip_length", True)))
        self.ctrl_use_compression.setChecked(bool(c.get("use_compression", False)))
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
            "brightness": self.strip_brightness.value(),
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
        if idx < 0 or idx >= len(self.led_strips):
            # Allow previewing directly from the editor form without selecting a saved strip.
            strip = self._strip_from_form()
        else:
            strip = self.led_strips[idx]
        name = strip.get("name", "LedStrip")
        width = max(1, int(strip.get("width", 1)))
        height = max(1, int(strip.get("height", 1)))
        arrangement = strip.get("led_strip_arrangement", "TopDownLeftRight")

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
        is_alternating = "Alternate" in (arrangement or "")
        total_leds = max(1, int(width) * int(height))
        if is_alternating:
            # Keep full landscape matrix for alternating pattern preview.
            return 32, 8
        # Match the UI preview cap for non-alternating.
        return 1, min(total_leds, 24)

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

        sequence_len = len(coords)
        strip_span = max(1, sequence_len)
        strip_start = output_index * strip_span
        brightness_pct = int(strip.get("brightness", 100))
        if brightness_pct <= 100:
            brightness_byte = max(0, min(255, int(brightness_pct * 255 / 100)))
        else:
            brightness_byte = max(0, min(255, brightness_pct))

        self.log_queue.put("=== Live Preview (Hardware) ===")
        self.log_queue.put(
            f'Strip="{strip_name}" | Arrangement={arrangement} | Demo={demo_w}x{demo_h} | '
            f'Controller="{controller_name}" ({ctrl_type}) | Port={port} | Baud={baud}'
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
                    self._send_wemos_cmd(ser, b"Z" + bytes([output_index, 7]) + self._word_be(strip_span))
                    self._send_wemos_cmd(ser, b"B" + bytes([output_index, 7, brightness_byte]))

                    # Bounce direction preview with color cycling.
                    color_cycle = [
                        (255, 0, 0),    # red
                        (255, 128, 0),  # orange
                        (255, 255, 0),  # yellow
                        (0, 255, 0),    # green
                        (0, 180, 255),  # cyan
                        (0, 80, 255),   # blue
                        (180, 0, 255),  # purple
                        (255, 0, 180),  # magenta
                    ]
                    trail_colors = [
                        (180, 0, 0),
                        (110, 0, 0),
                    ]

                    direction_indices = list(range(sequence_len))
                    if sequence_len > 1:
                        direction_indices += list(range(sequence_len - 2, 0, -1))

                    prev_led = None
                    prev2_led = None
                    for step_i, local_idx in enumerate(direction_indices):
                        active_led = strip_start + local_idx
                        ar, ag, ab = color_cycle[step_i % len(color_cycle)]

                        # Clear, then draw trail + active, then output.
                        self._send_wemos_cmd(ser, b"C")
                        if prev2_led is not None:
                            tr, tg, tb = trail_colors[1]
                            self._send_wemos_cmd(
                                ser, b"F" + self._word_be(prev2_led) + self._word_be(1) + bytes([tr, tg, tb])
                            )
                        if prev_led is not None:
                            tr, tg, tb = trail_colors[0]
                            self._send_wemos_cmd(
                                ser, b"F" + self._word_be(prev_led) + self._word_be(1) + bytes([tr, tg, tb])
                            )
                        self._send_wemos_cmd(
                            ser, b"F" + self._word_be(active_led) + self._word_be(1) + bytes([ar, ag, ab])
                        )
                        self._send_wemos_cmd(ser, b"O")
                        prev2_led = prev_led
                        prev_led = active_led
                        time.sleep(0.06)

                    # Leave strip clean after preview.
                    self._send_wemos_cmd(ser, b"C")
                    self._send_wemos_cmd(ser, b"O")

                self.log_queue.put("Live Preview done.")
            except Exception as e:
                self.log_queue.put(f"Live Preview failed: {e}")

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
            self._write_xml_value(ctrl, "UseCompression", str(bool(c.get("use_compression", False))).lower())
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
            self._write_xml_value(strip, "Brightness", int(s.get("brightness", 100)))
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
                    "use_compression": self._text_to_bool(child_text(cnode, "UseCompression", "true"), True),
                    "test_on_connect": self._text_to_bool(child_text(cnode, "TestOnConnect", "true"), True),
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
        dof_path = ""
        if sys.platform == "darwin":
            dof_path = str(Path.home() / "Library/Application Support/VPinballX/10.8/directoutputconfig")

        root = ET.Element(
            "GlobalConfig",
            {"xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance", "xmlns:xsd": "http://www.w3.org/2001/XMLSchema"},
        )
        self._write_xml_value(root, "DOFPath", dof_path)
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


def _screen_label(screen, index: int) -> str:
    geom = screen.geometry()
    name = (screen.name() or f"Display {index + 1}").strip()
    return (
        f"{index + 1}. {name} "
        f"({geom.width()}x{geom.height()} at {geom.x()},{geom.y()})"
    )


def _load_app_state() -> dict:
    with contextlib.suppress(Exception):
        data = json.loads(APP_STATE_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    return {}


def _save_app_state(state: dict):
    APP_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    APP_STATE_PATH.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _screen_state_payload(screen, index: int = 0) -> dict:
    geom = screen.geometry() if screen is not None else None
    return {
        "name": (screen.name() or "").strip() if screen is not None else "",
        "label": _screen_label(screen, index) if screen is not None else "",
        "x": int(geom.x()) if geom is not None else 0,
        "y": int(geom.y()) if geom is not None else 0,
        "width": int(geom.width()) if geom is not None else 0,
        "height": int(geom.height()) if geom is not None else 0,
    }


def _find_saved_screen(app: QApplication, saved: dict):
    screens = app.screens()
    if not screens:
        return None
    target_name = str(saved.get("name", "") or "").strip()
    target_geom = (
        int(saved.get("x", 0)),
        int(saved.get("y", 0)),
        int(saved.get("width", 0)),
        int(saved.get("height", 0)),
    )
    for screen in screens:
        geom = screen.geometry()
        if target_name and (screen.name() or "").strip() == target_name:
            return screen
        if (geom.x(), geom.y(), geom.width(), geom.height()) == target_geom:
            return screen
    return None


def _choose_startup_screen(app: QApplication):
    screens = app.screens()
    if len(screens) <= 1:
        return screens[0] if screens else None

    dlg = QDialog()
    dlg.setWindowTitle("Choose Display")
    dlg.setModal(True)
    layout = QVBoxLayout(dlg)
    layout.addWidget(QLabel("Multiple displays detected. Choose which screen to show Pincab Toolset on."))

    combo = QComboBox()
    for idx, screen in enumerate(screens):
        combo.addItem(_screen_label(screen, idx), screen)

    current = app.primaryScreen()
    if current is not None:
        current_index = screens.index(current) if current in screens else 0
        combo.setCurrentIndex(current_index)

    form = QFormLayout()
    form.addRow("Display", combo)
    layout.addLayout(form)

    btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    btns.accepted.connect(dlg.accept)
    btns.rejected.connect(dlg.reject)
    layout.addWidget(btns)

    if dlg.exec() != QDialog.Accepted:
        return current if current is not None else (screens[0] if screens else None)
    return combo.currentData()


def _show_window_on_screen(win: MainWindow, screen):
    if screen is None:
        win.showFullScreen()
        return

    geom = screen.availableGeometry()
    win.setGeometry(geom)
    win.move(geom.topLeft())
    win.show()
    handle = win.windowHandle()
    if handle is not None:
        handle.setScreen(screen)
    win.showFullScreen()


if __name__ == "__main__":
    app = QApplication([])
    app.setApplicationName(APP_TITLE)
    app.setStyleSheet(
        """
        QWidget {
            background: #e7e2d8;
            color: #2b251f;
            font-size: 13px;
        }
        QMainWindow, QDialog {
            background: #ddd7cc;
        }
        QTabWidget::pane {
            border: 1px solid #b8ae9f;
            background: #efe9de;
        }
        QTabBar::tab {
            background: #d6cfc2;
            color: #2f281f;
            border: 1px solid #b8ae9f;
            padding: 8px 12px;
            margin-right: 2px;
        }
        QTabBar::tab:selected {
            background: #f4eee2;
            border-bottom-color: #f4eee2;
            font-weight: 700;
        }
        QGroupBox {
            border: 1px solid #b8ae9f;
            border-radius: 8px;
            margin-top: 10px;
            padding-top: 10px;
            background: #efe9de;
            font-weight: 700;
        }
        QGroupBox::title {
            subcontrol-origin: margin;
            left: 10px;
            padding: 0 6px;
            color: #4b3f32;
            background: #efe9de;
        }
        QLineEdit, QComboBox, QSpinBox, QTextEdit, QListWidget {
            background: #fbf8f2;
            color: #241f1a;
            border: 1px solid #b5ab9b;
            border-radius: 6px;
            padding: 4px 6px;
            selection-background-color: #caa86a;
            selection-color: #1e1812;
        }
        QComboBox QAbstractItemView, QListWidget {
            background: #fbf8f2;
            color: #241f1a;
        }
        QLabel {
            background: transparent;
        }
        QPushButton {
            padding: 6px 12px;
            border: 1px solid #8d7d6c;
            border-radius: 6px;
            background: #b98c45;
            color: #1f1710;
            font-weight: 700;
        }
        QPushButton:hover {
            background: #c99a4f;
            border-color: #755d40;
        }
        QPushButton:pressed {
            background: #a97d39;
            border-color: #5f4a31;
            padding-top: 6px;
            padding-bottom: 4px;
        }
        QPushButton:disabled {
            color: #7e7267;
            background: #cbc3b7;
            border-color: #a89d8f;
        }
        QProgressBar {
            background: #fbf8f2;
            color: #241f1a;
            border: 1px solid #b5ab9b;
            border-radius: 6px;
            text-align: center;
        }
        QProgressBar::chunk {
            background: #b98c45;
            border-radius: 5px;
        }
        QScrollArea {
            border: none;
        }
        """
    )
    state = _load_app_state()
    selected_screen = _find_saved_screen(app, state.get("startup_screen", {}))
    if selected_screen is None:
        selected_screen = _choose_startup_screen(app)
        if selected_screen is not None:
            screens = app.screens()
            screen_index = screens.index(selected_screen) if selected_screen in screens else 0
            state["startup_screen"] = _screen_state_payload(selected_screen, screen_index)
            _save_app_state(state)
    win = MainWindow()
    _show_window_on_screen(win, selected_screen)
    app.exec()
