import json
import contextlib
import tkinter as tk
import time
import re
import random
import os
import shutil
import struct
import zlib
import glob
import sys
import fcntl
import copy
import webbrowser
import xml.etree.ElementTree as ET
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from array import array

_BUNDLE_ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))

from .utils import (
    TEENSY_DIR,
    WEMOS_DIR,
    best_serial_port,
    collect_pico_usb_devices,
    collect_serial_port_details,
    collect_teensy_usb_devices,
    collect_usb_devices_by_tokens,
    collect_wemos_usb_devices,
    firmware_names,
    hidraw_devices,
    joystick_devices,
    lsusb_lines,
    match_serial_port_for_device,
    preferred_esptool_cmd,
    preferred_teensy_cli,
    looks_like_teensy_serial_detail,
    run_cmd,
    run_esptool,
    serial,
    serial_norm,
    serial_ports,
)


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
SAINSMART_OUTPUT_CHOICES = [
    "Select",
    "Flipper left solenoid",
    "Flipper right solenoid",
    "Left slingshot",
    "Right slingshot",
    "Knocker",
    "Bumper 1",
    "Bumper 2",
    "Bumper 3",
    "Bumper 4",
]

WEMOS_OUTPUT_PIN_MAP = [
    (1, "D1/GPIO5"),
    (2, "D2/GPIO4"),
    (3, "D5/GPIO14"),
    (4, "D6/GPIO12"),
    (5, "D7/GPIO13"),
    (6, "D8/GPIO15"),
    (7, "RX/GPIO3"),
    (8, "TX/GPIO1"),
]

LED_STRIP_ARRANGEMENTS = [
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


def default_controller_port():
    ports = []
    with contextlib.suppress(Exception):
        ports = serial_ports()
    preferred = best_serial_port(ports)
    if preferred:
        return preferred
    for candidate in ("/dev/ttyUSB0", "/dev/ttyACM0", "COM3"):
        if candidate in ports or not ports:
            return candidate
    return ports[0] if ports else "/dev/ttyUSB0"


def normalize_usb_id_token(value):
    txt = str(value or "").strip().lower()
    if not txt:
        return "unknown"
    m = re.search(r"([0-9a-f]{4})", txt)
    return f"0x{m.group(1)}" if m else txt


def asset_path(filename: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
    return base / "assets" / filename


def controller_slot_to_dof_port(slot: int) -> int:
    slot_num = max(1, min(8, int(slot)))
    return ((slot_num - 1) * 3) + 1


def dof_port_to_controller_slot(dof_port: int) -> int:
    port_num = max(1, int(dof_port))
    return max(1, min(8, ((port_num - 1) // 3) + 1))


def default_arrangement_for_strip_type(name: str) -> str:
    text = str(name or "").strip().lower()
    if text.startswith("right playfield strip") or text == "right strip":
        return "TopDownRightLeft"
    if text.startswith("left playfield strip") or text == "left strip":
        return "TopDownLeftRight"
    return "TopDownLeftRight"


class BaseTab(ttk.Frame):
    title = ""

    def __init__(self, master, app, **kwargs):
        super().__init__(master, padding=10, **kwargs)
        self.app = app

    def log(self, message: str):
        self.app.log(message)

    def refresh(self):
        pass

    def _build_overview_section(self, heading: str, description: str, resources=None):
        box = ttk.LabelFrame(self, text=heading, padding=12)
        box.pack(fill="x", pady=(0, 10))
        ttk.Label(
            box,
            text=str(description or "").strip(),
            justify="left",
            wraplength=980,
        ).pack(anchor="w")
        resource_items = [(label, url) for label, url in list(resources or []) if str(label).strip() and str(url).strip()]
        if resource_items:
            row = ttk.Frame(box)
            row.pack(fill="x", pady=(12, 0))
            for idx, (label, url) in enumerate(resource_items):
                ttk.Button(row, text=label, command=lambda u=url: self._open_url(u)).pack(
                    side="left",
                    padx=((8, 0) if idx else (0, 0)),
                )

    @staticmethod
    def _udev_rule_dir():
        path = Path.home() / ".local" / "share" / "pincab-toolset" / "udev"
        path.mkdir(parents=True, exist_ok=True)
        return path

    @staticmethod
    def _udev_slug(text: str):
        slug = re.sub(r"[^a-z0-9]+", "-", str(text or "").strip().lower()).strip("-")
        return slug or "device"

    @staticmethod
    def _build_udev_rule_text(name: str, vendor=None, product=None, serial_text: str = "", subsystems=None):
        subsystems = list(subsystems or [])
        serial_norm = str(serial_text or "").strip()
        if vendor is None or product is None:
            raise RuntimeError("Device VID/PID is required to create a udev rule.")
        vid = f"{int(vendor) & 0xFFFF:04x}"
        pid = f"{int(product) & 0xFFFF:04x}"
        serial_clause = f', ATTRS{{serial}}=="{serial_norm}"' if serial_norm and serial_norm.lower() != "unknown" else ""
        lines = [f"# Pincab Toolset udev rule for {name}"]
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
                    f'KERNEL=="hidraw*", ATTRS{{idVendor}}=="{vid}", ATTRS{{idProduct}}=="{pid}"{serial_clause}, MODE="0666", TAG+="uaccess"'
                )
        return "\n".join(lines) + "\n"

    def _copy_to_clipboard(self, text: str):
        self.clipboard_clear()
        self.clipboard_append(text)

    def _open_url(self, url: str):
        try:
            webbrowser.open(url)
            self.log(f"Opened {url}")
        except Exception as exc:
            messagebox.showwarning(self.title or "Open Link", f"Failed to open link.\n\n{exc}")

    def _show_image_dialog(self, title: str, filename: str, parent=None):
        owner = parent or self.winfo_toplevel()
        dlg = tk.Toplevel(owner)
        dlg.title(title)
        dlg.geometry("1200x1000")
        dlg.minsize(960, 800)
        dlg.transient(owner)
        dlg.lift()
        dlg.focus_force()
        with contextlib.suppress(Exception):
            dlg.grab_set()

        outer = ttk.Frame(dlg, padding=10)
        outer.pack(fill="both", expand=True)

        top = ttk.Frame(outer)
        top.pack(fill="x", pady=(0, 8))
        ttk.Button(top, text="Close", command=dlg.destroy).pack(side="right")

        holder = ttk.Frame(outer)
        holder.pack(fill="both", expand=True)

        path = asset_path(filename)
        if path.exists():
            try:
                image = tk.PhotoImage(file=str(path))
                image = image.subsample(2, 2)
                label = tk.Label(holder, image=image, bg="#ffffff")
                label.image = image
                label.pack(fill="both", expand=True)
                return
            except Exception:
                pass

        ttk.Label(holder, text=f"Image not found: {filename}").pack(anchor="center", expand=True)

    def _write_udev_rule_file(self, display_name: str, rule_text: str):
        out_path = self._udev_rule_dir() / f"99-pincab-{self._udev_slug(display_name)}.rules"
        out_path.write_text(rule_text, encoding="utf-8")
        install_cmd = (
            f"sudo cp '{out_path}' /etc/udev/rules.d/ && "
            "sudo udevadm control --reload-rules && sudo udevadm trigger"
        )

        dlg = tk.Toplevel(self)
        dlg.title("Create Udev Rule")
        dlg.geometry("920x700")
        dlg.transient(self.winfo_toplevel())
        dlg.grab_set()

        def _close_dialog():
            with contextlib.suppress(Exception):
                dlg.grab_release()
            dlg.destroy()

        dlg.protocol("WM_DELETE_WINDOW", _close_dialog)

        layout = ttk.Frame(dlg, padding=10)
        layout.pack(fill="both", expand=True)

        summary = ttk.Label(
            layout,
            text=(
                f"Udev rule written to:\n{out_path}\n\n"
                "The rule file was created locally. Run the install command below to copy it into "
                "/etc/udev/rules.d and reload udev."
            ),
            justify="left",
        )
        summary.pack(fill="x")

        cmd_box = tk.Text(layout, height=4, wrap="word")
        cmd_box.insert("1.0", install_cmd)
        cmd_box.configure(state="disabled")
        cmd_box.pack(fill="x", pady=(10, 10))

        btn_row = ttk.Frame(layout)
        btn_row.pack(side="bottom", fill="x", pady=(10, 0))
        ttk.Button(
            btn_row,
            text="Copy Command",
            command=lambda: self._copy_to_clipboard(install_cmd),
        ).pack(side="left")
        ttk.Button(btn_row, text="Close", command=_close_dialog).pack(side="right")

        rule_box = tk.Text(layout, wrap="word")
        rule_box.insert("1.0", rule_text)
        rule_box.configure(state="disabled")
        rule_box.pack(fill="both", expand=True)

        self.log(f"Udev rule written: {out_path}")


class WemosTab(BaseTab):
    title = "Wemos"
    PRODUCT_URL = "https://www.wemos.cc/en/latest/d1/d1_mini.html"
    DOCS_URL = "https://www.wemos.cc/en/latest/"

    def __init__(self, master, app, **kwargs):
        super().__init__(master, app, **kwargs)
        self.preview_image = None
        hero = ttk.Frame(self)
        hero.pack(fill="x")

        overview = ttk.LabelFrame(hero, text="Wemos Overview", padding=12)
        overview.pack(side="left", fill="both", expand=True)
        ttk.Label(
            overview,
            text=(
                "Wemos D1 mini style ESP8266 controllers are commonly used for addressable LED output in pincab builds. "
                "Use this tab to detect the board, flash firmware, and run quick LED strip tests."
            ),
            justify="left",
            wraplength=640,
        ).pack(anchor="w")
        overview_actions = ttk.Frame(overview)
        overview_actions.pack(fill="x", pady=(12, 0))
        ttk.Button(overview_actions, text="Open Product Page", command=lambda: self._open_url(self.PRODUCT_URL)).pack(side="left")
        ttk.Button(overview_actions, text="Open Wemos Docs", command=lambda: self._open_url(self.DOCS_URL)).pack(
            side="left", padx=(8, 0)
        )
        overview_actions_2 = ttk.Frame(overview)
        overview_actions_2.pack(fill="x", pady=(8, 0))
        ttk.Button(overview_actions_2, text="Detect", command=self.detect_device).pack(side="left")
        ttk.Button(overview_actions_2, text="Read Wemos Info", command=self.read_info).pack(side="left", padx=(8, 0))
        ttk.Button(overview_actions_2, text="Flash Wemos", command=self.flash).pack(side="left", padx=(8, 0))
        ttk.Button(overview_actions_2, text="Wemos Access", command=self.show_wemos_access_dialog).pack(side="left", padx=(8, 0))
        overview_actions_3 = ttk.Frame(overview)
        overview_actions_3.pack(fill="x", pady=(8, 0))
        ttk.Button(overview_actions_3, text="Chase Test", command=self.run_chase_test).pack(side="left")
        ttk.Button(overview_actions_3, text="Pulse Test", command=self.run_pulse_test).pack(side="left", padx=(8, 0))
        ttk.Button(overview_actions_3, text="Random Test", command=self.run_random_test).pack(side="left", padx=(8, 0))
        overview_status = ttk.Frame(overview)
        overview_status.pack(fill="x", pady=(8, 0))
        ttk.Label(overview_status, text="Status:").pack(side="left")
        self.save_state_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            overview_status,
            text="Save state for cabinet.xml",
            variable=self.save_state_var,
        ).pack(side="right")

        preview_box = ttk.LabelFrame(hero, text="Preview", padding=6)
        preview_box.pack(side="left", anchor="n", padx=(10, 0))
        self.preview_canvas = tk.Canvas(
            preview_box,
            width=280,
            height=130,
            bg="#20252b",
            highlightthickness=1,
            highlightbackground="#4c5562",
        )
        self.preview_canvas.pack()

        top_row = ttk.Frame(self)
        top_row.pack(fill="x", pady=(6, 0))

        top = ttk.LabelFrame(top_row, text="Wemos Flashing", padding=8)
        top.pack(side="left", fill="x", expand=True)

        self.port_var = tk.StringVar()
        self.fw_var = tk.StringVar()
        self.baud_var = tk.StringVar(value="921600")
        self.erase_var = tk.BooleanVar(value=False)
        self.detect_status_var = tk.StringVar(value="Not Detected")

        ttk.Label(top, text="Serial Port").pack(anchor="w")
        self.port_combo = ttk.Combobox(top, textvariable=self.port_var, state="readonly")
        self.port_combo.pack(fill="x", pady=(0, 8))

        ttk.Label(top, text="Firmware").pack(anchor="w")
        self.fw_combo = ttk.Combobox(top, textvariable=self.fw_var, state="readonly")
        self.fw_combo.pack(fill="x", pady=(0, 8))

        row = ttk.Frame(top)
        row.pack(fill="x", pady=(0, 8))
        ttk.Label(row, text="Baud").pack(side="left")
        self.baud_combo = ttk.Combobox(
            row,
            textvariable=self.baud_var,
            state="readonly",
            values=("2000000", "921600", "460800", "230400", "115200"),
            width=12,
        )
        self.baud_combo.pack(side="left", padx=(8, 16))
        ttk.Checkbutton(row, text="Erase Flash First", variable=self.erase_var).pack(side="left")

        self.detect_status_label = ttk.Label(overview_status, textvariable=self.detect_status_var)
        self.detect_status_label.pack(side="left", padx=(8, 0))
        self._set_detect_status(False)

        self._load_wemos_preview()

        info = ttk.LabelFrame(self, text="USB Inventory", padding=8)
        info.pack(fill="x", expand=False, pady=(6, 0))

        self.info = tk.Text(info, height=2, wrap="none")
        self.info.pack(fill="x", expand=False)

    def refresh(self):
        current_port = self.port_var.get().strip()
        current_fw = self.fw_var.get().strip()
        ports = serial_ports()
        self.port_combo["values"] = ports
        if current_port and current_port in ports:
            self.port_var.set(current_port)
        elif ports:
            self.port_combo.current(0)
        firmwares = firmware_names(WEMOS_DIR, "*.bin")
        self.fw_combo["values"] = firmwares
        if current_fw and current_fw in firmwares:
            self.fw_var.set(current_fw)
        elif firmwares and not self.fw_var.get():
            self.fw_combo.current(0)
        self.info.delete("1.0", "end")
        devices = collect_usb_devices_by_tokens(["wch", "cp210", "ch340", "usb-serial", "esp", "1a86:", "10c4:"])
        if devices:
            text = "\n".join(
                f"{dev['name']} | vendor={dev['vendor']} product={dev['product']}" for dev in devices
            )
        else:
            text = "\n".join(lsusb_lines()) if lsusb_lines() else "lsusb unavailable."
        self.info.insert("1.0", text)
        self.log(f"Wemos scan found {len(ports)} serial port(s) and {len(devices)} likely USB device(s).")

    def detect_device(self):
        devices = collect_wemos_usb_devices()
        port_details = collect_serial_port_details()
        matched_ports = []
        seen = set()
        for dev in devices:
            port = match_serial_port_for_device(dev, port_details)
            if port and port not in seen:
                seen.add(port)
                matched_ports.append(port)

        if not matched_ports:
            self._set_detect_status(False)
            self.log("No Wemos/ESP serial device detected.")
            return

        chosen = best_serial_port(matched_ports)
        self.refresh()
        self.port_combo["values"] = matched_ports
        self.port_var.set(chosen)
        self._set_detect_status(True, chosen)
        self.log(f"Wemos detect: {chosen}")
        self._run_detect_flash(chosen)

    def read_info(self):
        port = self.port_var.get().strip()
        baud = self.baud_var.get().strip() or "921600"
        fw = self.fw_var.get().strip()
        esptool = preferred_esptool_cmd()

        self.info.delete("1.0", "end")
        lines = [
            "=== Wemos Device Info ===",
            f"Selected Port: {port or '(none)'}",
            f"Port Detected: {'yes' if port and port in serial_ports() else 'no'}",
            f"Baud: {baud}",
            f"Selected Firmware: {fw or '(none)'}",
            f"Available Wemos Firmware Files: {len(firmware_names(WEMOS_DIR, '*.bin'))}",
            f"esptool Path: {esptool or '(missing)'}",
            "",
        ]
        devices = collect_usb_devices_by_tokens(["wch", "cp210", "ch340", "usb-serial", "esp", "1a86:", "10c4:"])
        if devices:
            lines.append(f"Likely Wemos/ESP USB Devices: {len(devices)}")
            lines.extend(
                f"{idx}. {dev['name']} | vendor={dev['vendor']} product={dev['product']}"
                for idx, dev in enumerate(devices, 1)
            )
        else:
            lines.append("Likely Wemos/ESP USB Devices: 0")
        self.info.insert("1.0", "\n".join(lines))
        self.log("Read Wemos Info completed in Tk app.")

    def flash(self):
        port = self.port_var.get().strip()
        fw = self.fw_var.get().strip()
        baud = self.baud_var.get().strip() or "921600"
        esptool = preferred_esptool_cmd()

        if not port:
            self.log("Select a serial port first.")
            return
        if not fw:
            self.log("Select a Wemos firmware first.")
            return
        if not esptool:
            self.log("esptool not available in this app build.")
            return

        fw_path = str(WEMOS_DIR / fw)

        def task():
            self.log(f"Flashing Wemos on {port} with {fw}.")
            if self.erase_var.get():
                erase_args = ["--port", port, "erase_flash"]
                if esptool == "__embedded_esptool__":
                    rc, output = run_esptool(erase_args)
                else:
                    rc, output = run_cmd([esptool] + erase_args)
                self.log(output or "erase_flash completed.")
                if rc != 0:
                    self.log(f"erase_flash failed with exit {rc}")
                    return
            write_args = ["--port", port, "--baud", baud, "write_flash", "0x00000", fw_path]
            if esptool == "__embedded_esptool__":
                rc, output = run_esptool(write_args)
            else:
                rc, output = run_cmd([esptool] + write_args)
            self.log(output or "write_flash completed.")
            self.log("Wemos flash finished." if rc == 0 else f"Wemos flash failed with exit {rc}.")

        self.app.run_async(task, on_error_message="Wemos flash failed")

    @staticmethod
    def _word_be(value: int):
        v = int(value) & 0xFFFF
        return bytes([(v >> 8) & 0xFF, v & 0xFF])

    @staticmethod
    def _wait_controller_ack(ser_obj, timeout_s: float = 1.0):
        end = time.time() + max(0.05, float(timeout_s))
        while time.time() < end:
            byte = ser_obj.read(1)
            if not byte:
                continue
            if byte == b"A":
                return
            if byte == b"N":
                raise RuntimeError("controller returned NACK")
        raise RuntimeError("timeout waiting for ACK")

    def _send_wemos_cmd(self, ser_obj, payload: bytes, expect_ack: bool = True):
        ser_obj.write(payload)
        ser_obj.flush()
        if expect_ack:
            self._wait_controller_ack(ser_obj)

    def _flash_all_wemos_outputs(self, ser_obj, total_outputs: int, strip_len: int, color: bytes):
        self._send_wemos_cmd(ser_obj, b"C")
        for output_index in range(total_outputs):
            strip_start = output_index * strip_len
            self._send_wemos_cmd(
                ser_obj,
                b"F" + self._word_be(strip_start) + self._word_be(strip_len) + color,
            )
        self._send_wemos_cmd(ser_obj, b"O")

    def run_chase_test(self):
        if serial is None:
            self.log("pyserial is missing in this runtime.")
            return
        port = self.port_var.get().strip()
        if not port:
            self.log("Select or detect a Wemos serial port first.")
            return
        try:
            requested_baud = int(self.baud_var.get().strip() or "921600")
        except Exception:
            requested_baud = 921600

        def task():
            self.log("=== Wemos Chase Test ===")
            self.log(f"Port: {port}")
            self.log("Pattern: ports 1..8, LEDs 1..144 sequentially")
            baud_candidates = []
            for candidate in (2000000, requested_baud, 921600, 460800, 230400, 115200):
                if candidate not in baud_candidates:
                    baud_candidates.append(candidate)
            self.log("Controller baud probe order: " + ", ".join(str(b) for b in baud_candidates))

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
                    self.log(f"Trying controller baud: {baud}")
                    with serial.Serial(port=port, baudrate=baud, timeout=0.15, write_timeout=0.25) as ser_obj:
                        try:
                            ser_obj.reset_input_buffer()
                            ser_obj.reset_output_buffer()
                        except Exception:
                            pass
                        time.sleep(0.06)

                        for output_index in range(8):
                            self._send_wemos_cmd(ser_obj, b"Z" + bytes([output_index, 7]) + self._word_be(strip_len))
                            self._send_wemos_cmd(ser_obj, b"B" + bytes([output_index, 7, brightness]))

                        self._send_wemos_cmd(ser_obj, b"L" + self._word_be(strip_len))
                        for output_index in range(8):
                            strip_start = output_index * strip_len
                            cr, cg, cb = colors[output_index % len(colors)]
                            for local_idx in range(strip_len):
                                self._send_wemos_cmd(ser_obj, b"C")
                                self._send_wemos_cmd(
                                    ser_obj,
                                    b"F" + self._word_be(strip_start + local_idx) + self._word_be(1) + bytes([cr, cg, cb]),
                                )
                                self._send_wemos_cmd(ser_obj, b"O")
                        self._send_wemos_cmd(ser_obj, b"C")
                        self._send_wemos_cmd(ser_obj, b"O")
                    used_baud = baud
                    break
                except Exception as exc:
                    last_error = exc
                    self.log(f"Controller baud {baud} failed: {exc}")

            if used_baud is None:
                raise RuntimeError(str(last_error) if last_error else "No controller baud responded.")
            self.detect_status_var.set(f"Detected: {port}")
            self.log(f"Wemos chase test complete on {port} at {used_baud} baud.")

        self.app.run_async(task, on_error_message="Wemos chase test failed")

    def _run_detect_flash(self, port: str):
        if serial is None:
            self.log("pyserial is missing in this runtime.")
            return
        try:
            requested_baud = int(self.baud_var.get().strip() or "921600")
        except Exception:
            requested_baud = 921600

        def task():
            self.log("=== Wemos Detect Flash ===")
            self.log(f"Port: {port}")
            baud_candidates = []
            for candidate in (2000000, requested_baud, 921600, 460800, 230400, 115200):
                if candidate not in baud_candidates:
                    baud_candidates.append(candidate)

            strip_len = 144
            total_outputs = 8
            brightness = 180
            used_baud = None
            last_error = None

            for baud in baud_candidates:
                try:
                    self.log(f"Trying detect flash at baud: {baud}")
                    with serial.Serial(port=port, baudrate=baud, timeout=0.15, write_timeout=0.25) as ser_obj:
                        try:
                            ser_obj.reset_input_buffer()
                            ser_obj.reset_output_buffer()
                        except Exception:
                            pass
                        time.sleep(0.06)

                        self._send_wemos_cmd(ser_obj, b"L" + self._word_be(strip_len))
                        for output_index in range(total_outputs):
                            self._send_wemos_cmd(ser_obj, b"Z" + bytes([output_index, 7]) + self._word_be(strip_len))
                            self._send_wemos_cmd(ser_obj, b"B" + bytes([output_index, 7, brightness]))

                        for _ in range(3):
                            self._flash_all_wemos_outputs(ser_obj, total_outputs, strip_len, bytes([255, 255, 255]))
                            time.sleep(0.18)
                            self._send_wemos_cmd(ser_obj, b"C")
                            self._send_wemos_cmd(ser_obj, b"O")
                            time.sleep(0.14)
                    used_baud = baud
                    break
                except Exception as exc:
                    last_error = exc
                    self.log(f"Detect flash baud {baud} failed: {exc}")

            if used_baud is None:
                self.log(f"Detect flash skipped: {last_error or 'no controller baud responded'}")
            else:
                self.baud_var.set(str(used_baud))
                self._set_detect_status(True, port)
                self.log(f"Detect flash complete on {port} at {used_baud} baud.")

        self.app.run_async(task, on_error_message="Wemos detect flash failed")

    def run_pulse_test(self):
        if serial is None:
            self.log("pyserial is missing in this runtime.")
            return
        port = self.port_var.get().strip()
        if not port:
            self.log("Select or detect a Wemos serial port first.")
            return
        try:
            requested_baud = int(self.baud_var.get().strip() or "921600")
        except Exception:
            requested_baud = 921600

        def task():
            self.log("=== Wemos Pulse Test ===")
            self.log(f"Port: {port}")
            self.log("Pattern: all LEDs on all 8 ports flash 5 times")
            baud_candidates = []
            for candidate in (2000000, requested_baud, 921600, 460800, 230400, 115200):
                if candidate not in baud_candidates:
                    baud_candidates.append(candidate)

            strip_len = 144
            total_outputs = 8
            brightness = 220
            used_baud = None
            last_error = None

            for baud in baud_candidates:
                try:
                    self.log(f"Trying pulse test at baud: {baud}")
                    with serial.Serial(port=port, baudrate=baud, timeout=0.15, write_timeout=0.25) as ser_obj:
                        try:
                            ser_obj.reset_input_buffer()
                            ser_obj.reset_output_buffer()
                        except Exception:
                            pass
                        time.sleep(0.06)

                        self._send_wemos_cmd(ser_obj, b"L" + self._word_be(strip_len))
                        for output_index in range(total_outputs):
                            self._send_wemos_cmd(ser_obj, b"Z" + bytes([output_index, 7]) + self._word_be(strip_len))
                            self._send_wemos_cmd(ser_obj, b"B" + bytes([output_index, 7, brightness]))

                        for _ in range(5):
                            self._flash_all_wemos_outputs(ser_obj, total_outputs, strip_len, bytes([255, 255, 255]))
                            time.sleep(0.2)
                            self._send_wemos_cmd(ser_obj, b"C")
                            self._send_wemos_cmd(ser_obj, b"O")
                            time.sleep(0.18)
                    used_baud = baud
                    break
                except Exception as exc:
                    last_error = exc
                    self.log(f"Pulse test baud {baud} failed: {exc}")

            if used_baud is None:
                raise RuntimeError(str(last_error) if last_error else "No controller baud responded.")
            self._set_detect_status(True, port)
            self.log(f"Wemos pulse test complete on {port} at {used_baud} baud.")

        self.app.run_async(task, on_error_message="Wemos pulse test failed")

    def run_random_test(self):
        if serial is None:
            self.log("pyserial is missing in this runtime.")
            return
        port = self.port_var.get().strip()
        if not port:
            self.log("Select or detect a Wemos serial port first.")
            return
        try:
            requested_baud = int(self.baud_var.get().strip() or "921600")
        except Exception:
            requested_baud = 921600

        def task():
            self.log("=== Wemos Random Test ===")
            self.log(f"Port: {port}")
            self.log("Pattern: random colors and motion across 6 ports for 5 seconds")
            baud_candidates = []
            for candidate in (2000000, requested_baud, 921600, 460800, 230400, 115200):
                if candidate not in baud_candidates:
                    baud_candidates.append(candidate)

            strip_len = 144
            total_outputs = 6
            brightness = 220
            used_baud = None
            last_error = None

            for baud in baud_candidates:
                try:
                    self.log(f"Trying random test at baud: {baud}")
                    with serial.Serial(port=port, baudrate=baud, timeout=0.15, write_timeout=0.25) as ser_obj:
                        try:
                            ser_obj.reset_input_buffer()
                            ser_obj.reset_output_buffer()
                        except Exception:
                            pass
                        time.sleep(0.06)

                        self._send_wemos_cmd(ser_obj, b"L" + self._word_be(strip_len))
                        for output_index in range(total_outputs):
                            self._send_wemos_cmd(ser_obj, b"Z" + bytes([output_index, 7]) + self._word_be(strip_len))
                            self._send_wemos_cmd(ser_obj, b"B" + bytes([output_index, 7, brightness]))

                        end_time = time.time() + 5.0
                        while time.time() < end_time:
                            self._send_wemos_cmd(ser_obj, b"C")
                            for output_index in range(total_outputs):
                                strip_start = output_index * strip_len
                                segment_len = random.randint(4, min(24, strip_len))
                                segment_pos = random.randint(0, strip_len - segment_len)
                                color = bytes(
                                    [
                                        random.randint(0, 255),
                                        random.randint(0, 255),
                                        random.randint(0, 255),
                                    ]
                                )
                                self._send_wemos_cmd(
                                    ser_obj,
                                    b"F"
                                    + self._word_be(strip_start + segment_pos)
                                    + self._word_be(segment_len)
                                    + color,
                                )
                            self._send_wemos_cmd(ser_obj, b"O")
                            time.sleep(0.08)

                        self._send_wemos_cmd(ser_obj, b"C")
                        self._send_wemos_cmd(ser_obj, b"O")
                    used_baud = baud
                    break
                except Exception as exc:
                    last_error = exc
                    self.log(f"Random test baud {baud} failed: {exc}")

            if used_baud is None:
                raise RuntimeError(str(last_error) if last_error else "No controller baud responded.")
            self._set_detect_status(True, port)
            self.log(f"Wemos random test complete on {port} at {used_baud} baud.")

        self.app.run_async(task, on_error_message="Wemos random test failed")

    def _set_detect_status(self, detected: bool, port: str = ""):
        if detected:
            self.detect_status_var.set(f"Detected: {port}" if port else "Detected")
            self.detect_status_label.configure(foreground="#0a7a0a")
        else:
            self.detect_status_var.set("Not Detected")
            self.detect_status_label.configure(foreground="#a00000")

    def _load_wemos_preview(self):
        image_path = asset_path("wemospreview.png")
        c = self.preview_canvas
        c.delete("all")
        canvas_w = int(c.cget("width"))
        canvas_h = int(c.cget("height"))
        if not image_path.exists():
            c.create_text(canvas_w // 2, canvas_h // 2, text="Wemos\npreview", fill="#f0f3f7", font=("TkDefaultFont", 12, "bold"))
            return
        try:
            image = tk.PhotoImage(file=str(image_path))
            width = max(image.width(), 1)
            height = max(image.height(), 1)
            target_w = max(canvas_w - 4, 1)
            target_h = max(canvas_h - 4, 1)
            if width < target_w and height < target_h:
                zoom = max(1, min(target_w // width, target_h // height))
                if zoom > 1:
                    image = image.zoom(zoom, zoom)
                    width = max(image.width(), 1)
                    height = max(image.height(), 1)
            scale = max((width + target_w - 1) // target_w, (height + target_h - 1) // target_h, 1)
            if scale > 1:
                image = image.subsample(scale, scale)
            self.preview_image = image
            c.create_image(canvas_w // 2, canvas_h // 2, image=image)
        except Exception:
            c.create_text(canvas_w // 2, canvas_h // 2, text="Wemos\npreview", fill="#f0f3f7", font=("TkDefaultFont", 12, "bold"))

    def show_wemos_access_dialog(self):
        dlg = tk.Toplevel(self)
        dlg.title("Wemos Access")
        dlg.geometry("980x760")
        dlg.transient(self.winfo_toplevel())

        outer = ttk.Frame(dlg, padding=10)
        outer.pack(fill="both", expand=True)

        ttk.Label(
            outer,
            text="Use these commands to make new Wemos serial devices usable on this system.",
            justify="left",
        ).pack(anchor="w", pady=(0, 10))

        sections = [
            (
                "Access Rule",
                """sudo tee /etc/udev/rules.d/99-wemos-serial.rules >/dev/null <<'EOF'
SUBSYSTEM=="tty", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="7523", MODE="0666", TAG+="uaccess"
SUBSYSTEM=="tty", ATTRS{idVendor}=="10c4", ATTRS{idProduct}=="ea60", MODE="0666", TAG+="uaccess"
SUBSYSTEM=="tty", ATTRS{idVendor}=="0403", ATTRS{idProduct}=="6001", MODE="0666", TAG+="uaccess"
SUBSYSTEM=="tty", ATTRS{idVendor}=="303a", MODE="0666", TAG+="uaccess"
EOF""",
            ),
            (
                "Reload Rules",
                """sudo udevadm control --reload-rules
sudo udevadm trigger""",
            ),
            (
                "Add Dialout",
                """sudo usermod -aG dialout "$USER" """.strip(),
            ),
            (
                "Verify",
                """ls -l /dev/ttyUSB* /dev/ttyACM* 2>/dev/null""",
            ),
        ]

        for title, content in sections:
            box = ttk.LabelFrame(outer, text=title, padding=8)
            box.pack(fill="both", expand=True, pady=(0, 10))
            top = ttk.Frame(box)
            top.pack(fill="x", pady=(0, 6))
            ttk.Button(top, text="Open Prompt", command=self._open_terminal_prompt).pack(
                side="right", padx=(0, 8)
            )
            ttk.Button(top, text="Copy", command=lambda txt=content: self._copy_to_clipboard(txt)).pack(side="right")
            text = tk.Text(box, height=max(3, content.count("\n") + 1), wrap="none")
            text.pack(fill="both", expand=True)
            text.insert("1.0", content)
            text.configure(state="disabled")

        notes = ttk.Label(
            outer,
            text='After running `sudo usermod -aG dialout "$USER"`, log out and back in.',
            justify="left",
        )
        notes.pack(anchor="w", pady=(0, 10))

        ttk.Button(outer, text="Close", command=dlg.destroy).pack(anchor="e")

    def _open_terminal_prompt(self):
        terminals = [
            ["gnome-terminal", "--", "bash", "-i"],
            ["kgx", "--", "bash", "-i"],
            ["xfce4-terminal", "--command", "bash -i"],
            ["konsole", "-e", "bash", "-i"],
            ["x-terminal-emulator", "-e", "bash", "-i"],
            ["xterm", "-e", "bash", "-i"],
        ]
        for cmd in terminals:
            exe = cmd[0]
            if shutil.which(exe) is None:
                continue
            try:
                import subprocess

                subprocess.Popen(cmd)
                self.log(f"Opened terminal prompt using {exe}.")
                return
            except Exception:
                continue
        messagebox.showwarning(
            "Open Prompt",
            "No supported terminal launcher was found.\n\nUse Copy instead.",
        )


class TeensyTab(BaseTab):
    title = "Teensy"
    PRODUCT_URL = "https://www.pjrc.com/store/teensy40.html"
    DOCS_URL = "https://www.pjrc.com/teensy/"

    def __init__(self, master, app, **kwargs):
        super().__init__(master, app, **kwargs)
        self.preview_image = None
        hero = ttk.Frame(self)
        hero.pack(fill="x")

        overview = ttk.LabelFrame(hero, text="Teensy Overview", padding=12)
        overview.pack(side="left", fill="both", expand=True)
        ttk.Label(
            overview,
            text=(
                "PJRC Teensy boards are often used for fast LED output controllers and other low-latency cabinet devices. "
                "Use this tab to detect the board, flash matching firmware, and run quick output checks."
            ),
            justify="left",
            wraplength=640,
        ).pack(anchor="w")
        overview_actions = ttk.Frame(overview)
        overview_actions.pack(fill="x", pady=(12, 0))
        ttk.Button(overview_actions, text="Open Product Page", command=lambda: self._open_url(self.PRODUCT_URL)).pack(side="left")
        ttk.Button(overview_actions, text="Open PJRC Docs", command=lambda: self._open_url(self.DOCS_URL)).pack(
            side="left", padx=(8, 0)
        )
        overview_actions_2 = ttk.Frame(overview)
        overview_actions_2.pack(fill="x", pady=(8, 0))
        ttk.Button(overview_actions_2, text="Detect", command=self.detect_device).pack(side="left")
        ttk.Button(overview_actions_2, text="Read Teensy Info", command=self.read_info).pack(side="left", padx=(8, 0))
        ttk.Button(overview_actions_2, text="Flash Teensy", command=self.flash).pack(side="left", padx=(8, 0))
        ttk.Button(overview_actions_2, text="Create Udev Rule", command=self.create_udev_rule).pack(side="left", padx=(8, 0))
        overview_actions_3 = ttk.Frame(overview)
        overview_actions_3.pack(fill="x", pady=(8, 0))
        ttk.Button(overview_actions_3, text="Chase Test", command=self.run_chase_test).pack(side="left")
        ttk.Button(overview_actions_3, text="Pulse Test", command=self.run_pulse_test).pack(side="left", padx=(8, 0))
        ttk.Button(overview_actions_3, text="Random Test", command=self.run_random_test).pack(side="left", padx=(8, 0))
        overview_status = ttk.Frame(overview)
        overview_status.pack(fill="x", pady=(8, 0))
        ttk.Label(overview_status, text="Status:").pack(side="left")
        self.save_state_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            overview_status,
            text="Save state for cabinet.xml",
            variable=self.save_state_var,
        ).pack(side="right")

        preview_box = ttk.LabelFrame(hero, text="Preview", padding=6)
        preview_box.pack(side="left", anchor="n", padx=(10, 0))
        self.preview_canvas = tk.Canvas(
            preview_box,
            width=280,
            height=170,
            bg="#20252b",
            highlightthickness=1,
            highlightbackground="#4c5562",
        )
        self.preview_canvas.pack()

        top_row = ttk.Frame(self)
        top_row.pack(fill="x", pady=(10, 0))

        top = ttk.LabelFrame(top_row, text="Teensy Flashing", padding=8)
        top.pack(side="left", fill="x", expand=True)

        self.port_var = tk.StringVar()
        self.fw_var = tk.StringVar()
        self.mcu_var = tk.StringVar(value="TEENSY40")
        self.baud_var = tk.StringVar(value="2000000")
        self.detect_status_var = tk.StringVar(value="Not Detected")

        ttk.Label(top, text="Serial Port").pack(anchor="w")
        self.port_combo = ttk.Combobox(top, textvariable=self.port_var, state="readonly")
        self.port_combo.pack(fill="x", pady=(0, 8))

        ttk.Label(top, text="Firmware").pack(anchor="w")
        self.fw_combo = ttk.Combobox(top, textvariable=self.fw_var, state="readonly")
        self.fw_combo.pack(fill="x", pady=(0, 8))

        ttk.Label(top, text="MCU").pack(anchor="w")
        self.mcu_combo = ttk.Combobox(top, textvariable=self.mcu_var, state="readonly", values=("TEENSY32", "TEENSY40"))
        self.mcu_combo.pack(fill="x", pady=(0, 8))
        ttk.Label(top, text="Baud").pack(anchor="w")
        self.baud_combo = ttk.Combobox(
            top,
            textvariable=self.baud_var,
            state="readonly",
            values=("2000000", "921600", "460800", "230400", "115200"),
        )
        self.baud_combo.pack(fill="x", pady=(0, 8))
        self.detect_status_label = ttk.Label(overview_status, textvariable=self.detect_status_var)
        self.detect_status_label.pack(side="left", padx=(8, 0))
        self._set_detect_status(False)

        self._load_teensy_preview()

        info = ttk.LabelFrame(self, text="Teensy Info", padding=8)
        info.pack(fill="x", expand=False, pady=(10, 0))

        self.info = tk.Text(info, height=8, wrap="none")
        self.info.pack(fill="x", expand=False)

    def refresh(self):
        current_port = self.port_var.get().strip()
        current_fw = self.fw_var.get().strip()
        ports = serial_ports()
        self.port_combo["values"] = ports
        if current_port and current_port in ports:
            self.port_var.set(current_port)
        elif ports:
            self.port_combo.current(0)
        firmwares = firmware_names(TEENSY_DIR, "*.hex")
        self.fw_combo["values"] = firmwares
        if current_fw and current_fw in firmwares:
            self.fw_var.set(current_fw)
        elif firmwares and not self.fw_var.get():
            self.fw_combo.current(0)
        devices = collect_teensy_usb_devices()
        self.info.delete("1.0", "end")
        if devices:
            self.info.insert(
                "1.0",
                "\n".join(f"{dev['name']} | vendor={dev['vendor']} product={dev['product']}" for dev in devices),
            )
        else:
            self.info.insert("1.0", "No Teensy/PJRC USB device found in lsusb output.")
        self.log(f"Teensy scan found {len(ports)} serial port(s) and {len(devices)} likely USB device(s).")

    def detect_device(self):
        devices = collect_teensy_usb_devices()
        port_details = collect_serial_port_details()
        matched_ports = []
        seen = set()
        for dev in devices:
            port = match_serial_port_for_device(dev, port_details)
            if port and port not in seen:
                seen.add(port)
                matched_ports.append(port)
        for detail in port_details:
            port = str(detail.get("device", "") or "").strip()
            if port and port not in seen and looks_like_teensy_serial_detail(detail):
                seen.add(port)
                matched_ports.append(port)

        if matched_ports:
            chosen = best_serial_port(matched_ports)
            self.refresh()
            self.port_combo["values"] = matched_ports
            self.port_var.set(chosen)
            self._set_detect_status(True, chosen)
            self.log(f"Teensy detect: {chosen}")
            self._run_detect_flash(chosen)
            return

        if devices:
            self.refresh()
            self.port_var.set("")
            usb_label = str(devices[0].get("name", "") or "PJRC USB device")
            self._set_detect_status(True, "USB-only")
            self.log(f"Teensy detect: USB device present but no serial port exposed ({usb_label})")
            self.log("Teensy detect note: this USB mode does not expose a serial COM/tty port, so flash/output tests are unavailable.")
            return

        if not matched_ports:
            self._set_detect_status(False)
            self.log("No Teensy serial device detected.")
            return

    def read_info(self):
        port = self.port_var.get().strip()
        fw = self.fw_var.get().strip()
        cli = preferred_teensy_cli()
        devices = collect_teensy_usb_devices()
        fw_path = TEENSY_DIR / fw if fw else None
        serial_matches = [str(item.get("device", "") or "").strip() for item in collect_serial_port_details() if looks_like_teensy_serial_detail(item)]

        lines = [
            "=== Teensy Device Info ===",
            f"Selected Port: {port or '(none)'}",
            f"Port Detected: {'yes' if port and port in serial_ports() else 'no'}",
            f"USB Device Detected: {'yes' if devices else 'no'}",
            f"Likely Teensy Serial Ports: {', '.join(serial_matches) if serial_matches else '(none)'}",
            f"Selected MCU: {self.mcu_var.get().strip() or '(none)'}",
            f"Selected Firmware: {fw or '(none)'}",
            f"Firmware File Exists: {'yes' if fw_path and fw_path.exists() else 'no'}",
            f"Available Teensy Firmware Files: {len(firmware_names(TEENSY_DIR, '*.hex'))}",
            f"teensy_loader_cli Path: {cli or '(missing)'}",
            "",
            f"Detected Teensy/PJRC USB Devices: {len(devices)}",
        ]
        lines.extend(
            f"{idx}. {dev['name']} | vendor={dev['vendor']} product={dev['product']}"
            for idx, dev in enumerate(devices, 1)
        )
        self.info.delete("1.0", "end")
        self.info.insert("1.0", "\n".join(lines))
        self.log("Read Teensy Info completed in Tk app.")

    def flash(self):
        fw = self.fw_var.get().strip()
        cli = preferred_teensy_cli()
        if not fw:
            self.log("Select a Teensy firmware first.")
            return
        if not cli:
            self.log("teensy_loader_cli not found in PATH.")
            return

        mcu_map = {"TEENSY32": "mk20dx256", "TEENSY40": "imxrt1062"}
        fw_path = str(TEENSY_DIR / fw)

        def task():
            self.log(f"Flashing Teensy with {fw}.")
            rc, output = run_cmd([cli, "--mcu", mcu_map.get(self.mcu_var.get().strip(), "imxrt1062"), "-w", "-v", fw_path])
            self.log(output or "teensy_loader_cli completed.")
            self.log("Teensy flash finished." if rc == 0 else f"Teensy flash failed with exit {rc}.")

        self.app.run_async(task, on_error_message="Teensy flash failed")

    def _set_detect_status(self, detected: bool, port: str = ""):
        if detected:
            self.detect_status_var.set(f"Detected: {port}" if port else "Detected")
            self.detect_status_label.configure(foreground="#0a7a0a")
        else:
            self.detect_status_var.set("Not Detected")
            self.detect_status_label.configure(foreground="#a00000")

    def _load_teensy_preview(self):
        image_path = asset_path("Teensypreview.png")
        c = self.preview_canvas
        c.delete("all")
        if not image_path.exists():
            c.create_text(140, 85, text="Teensy\npreview", fill="#f0f3f7", font=("TkDefaultFont", 12, "bold"))
            return
        try:
            image = tk.PhotoImage(file=str(image_path))
            width = max(image.width(), 1)
            height = max(image.height(), 1)
            scale = max((width + 279) // 280, (height + 159) // 160, 1)
            if scale > 1:
                image = image.subsample(scale, scale)
            self.preview_image = image
            c.create_image(140, 85, image=image)
        except Exception:
            c.create_text(140, 85, text="Teensy\npreview", fill="#f0f3f7", font=("TkDefaultFont", 12, "bold"))

    def create_udev_rule(self):
        try:
            port = self.port_var.get().strip()
            if port:
                detail = None
                for candidate in collect_serial_port_details():
                    if str(candidate.get("device", "")).strip() == port:
                        detail = candidate
                        break
                if detail:
                    vendor = detail.get("vid", None)
                    product = detail.get("pid", None)
                    if vendor is not None and product is not None:
                        rule_text = self._build_udev_rule_text(
                            f"teensy-{Path(port).name}",
                            vendor=int(vendor),
                            product=int(product),
                            serial_text=str(detail.get("serial", "") or "").strip(),
                            subsystems=["usb", "tty"],
                        )
                        self._write_udev_rule_file(f"teensy-{Path(port).name}", rule_text)
                        return
            devices = collect_teensy_usb_devices()
            if not devices:
                raise RuntimeError("Detect a Teensy USB device first.")
            dev = devices[0]
            vendor = int(str(dev.get("vendor", "0")).lower().replace("0x", "") or "0", 16)
            product = int(str(dev.get("product", "0")).lower().replace("0x", "") or "0", 16)
            rule_text = self._build_udev_rule_text(
                "teensy-usb",
                vendor=vendor,
                product=product,
                serial_text=str(dev.get("serial", "") or "").strip(),
                subsystems=["usb", "tty"],
            )
            self._write_udev_rule_file("teensy-usb", rule_text)
        except Exception as exc:
            messagebox.showwarning("Create Udev Rule", f"Failed to create Teensy udev rule.\n\n{exc}")

    @staticmethod
    def _word_be(value: int):
        v = int(value) & 0xFFFF
        return bytes([(v >> 8) & 0xFF, v & 0xFF])

    @staticmethod
    def _wait_controller_ack(ser_obj, timeout_s: float = 1.0):
        end = time.time() + max(0.05, float(timeout_s))
        while time.time() < end:
            byte = ser_obj.read(1)
            if not byte:
                continue
            if byte == b"A":
                return
            if byte == b"N":
                raise RuntimeError("controller returned NACK")
        raise RuntimeError("timeout waiting for ACK")

    def _teensy_cmd_name(self, payload: bytes):
        if not payload:
            return "(empty)"
        return {
            b"L": "SET_STRIP_LEN",
            b"Z": "SET_OUTPUT_MODE",
            b"B": "SET_BRIGHTNESS",
            b"C": "CLEAR",
            b"F": "FILL",
            b"O": "SHOW",
        }.get(payload[:1], payload[:1].decode("ascii", errors="replace"))

    def _teensy_baud_candidates(self):
        try:
            preferred = int(str(self.baud_var.get()).strip() or "2000000")
        except Exception:
            preferred = 2000000
        out = []
        for baud in (preferred, 2000000, 921600, 460800, 230400, 115200):
            if baud not in out:
                out.append(baud)
        return tuple(out)

    def _send_cmd(self, ser_obj, payload: bytes, expect_ack: bool = True, label: str = ""):
        command_name = label or self._teensy_cmd_name(payload)
        ser_obj.write(payload)
        ser_obj.flush()
        if expect_ack:
            try:
                self._wait_controller_ack(ser_obj)
            except Exception as exc:
                raise RuntimeError(f"{command_name}: {exc}") from exc

    def _flash_all_outputs(self, ser_obj, total_outputs: int, strip_len: int, color: bytes):
        self._send_cmd(ser_obj, b"C", label="CLEAR")
        for output_index in range(total_outputs):
            strip_start = output_index * strip_len
            self._send_cmd(
                ser_obj,
                b"F" + self._word_be(strip_start) + self._word_be(strip_len) + color,
                label=f"FILL output={output_index + 1} len={strip_len}",
            )
        self._send_cmd(ser_obj, b"O", label="SHOW")

    def _run_detect_flash(self, port: str):
        if serial is None:
            self.log("pyserial is missing in this runtime.")
            return

        def task():
            baud_candidates = self._teensy_baud_candidates()
            strip_len = 144
            total_outputs = 6
            brightness = 180
            used_baud = None
            last_error = None
            self.log(f"Teensy detect flash baud order: {', '.join(str(b) for b in baud_candidates)}")
            for baud in baud_candidates:
                try:
                    self.log(f"Teensy detect flash attempt: baud={baud}")
                    with serial.Serial(port=port, baudrate=baud, timeout=0.15, write_timeout=0.25) as ser_obj:
                        try:
                            ser_obj.reset_input_buffer()
                            ser_obj.reset_output_buffer()
                        except Exception:
                            pass
                        self._send_cmd(ser_obj, b"L" + self._word_be(strip_len), label=f"SET_STRIP_LEN len={strip_len}")
                        for output_index in range(total_outputs):
                            self._send_cmd(ser_obj, b"Z" + bytes([output_index, 7]) + self._word_be(strip_len), label=f"SET_OUTPUT_MODE output={output_index + 1}")
                            self._send_cmd(ser_obj, b"B" + bytes([output_index, 7, brightness]), label=f"SET_BRIGHTNESS output={output_index + 1} brightness={brightness}")
                        for _ in range(3):
                            self._flash_all_outputs(ser_obj, total_outputs, strip_len, bytes([255, 255, 255]))
                            time.sleep(0.18)
                            self._send_cmd(ser_obj, b"C", label="CLEAR")
                            self._send_cmd(ser_obj, b"O", label="SHOW")
                            time.sleep(0.14)
                    used_baud = baud
                    break
                except Exception as exc:
                    last_error = exc
                    self.log(f"Teensy detect flash baud {baud} failed: {type(exc).__name__}: {exc}")
            if used_baud is not None:
                self._set_detect_status(True, port)
                self.log(f"Teensy detect flash complete on {port} at {used_baud} baud.")
            else:
                self.log(f"Teensy detect flash skipped: {last_error or 'no controller baud responded'}")

        self.app.run_async(task, on_error_message="Teensy detect flash failed")

    def run_chase_test(self):
        self._run_led_test("Teensy Chase Test", "ports 1..6, LEDs 1..144 sequentially", self._chase_task)

    def run_pulse_test(self):
        self._run_led_test("Teensy Pulse Test", "all LEDs on all 6 ports flash 5 times", self._pulse_task)

    def run_random_test(self):
        self._run_led_test("Teensy Random Test", "random colors and motion across 6 ports for 5 seconds", self._random_task)

    def _selected_port_looks_like_teensy(self, port: str):
        selected = str(port or "").strip()
        if not selected:
            return False
        for detail in collect_serial_port_details():
            device = str(detail.get("device", "") or "").strip()
            if device == selected:
                return looks_like_teensy_serial_detail(detail)
        low = selected.lower()
        return any(token in low for token in ("teensy", "pjrc", "16c0"))

    def _teensy_model_hint(self):
        devices = collect_teensy_usb_devices()
        if devices:
            name = str(devices[0].get("name", "") or "").lower()
            if "teensy 4.1" in name:
                return "Teensy 4.1"
            if "teensy 4.0" in name or "teensyduino serial" in name:
                return "Teensy 4.x or generic Teensyduino serial"
            if "teensy 3.2" in name or "teensy 3.1" in name:
                return "Teensy 3.1/3.2"
            if "teensy" in name:
                return devices[0].get("name", "Teensy")
        mcu = self.mcu_var.get().strip()
        if mcu == "TEENSY40":
            return "Teensy 4.0 (selected MCU)"
        if mcu == "TEENSY32":
            return "Teensy 3.2 (selected MCU)"
        return "unknown"

    def _teensy_usb_identity(self):
        devices = collect_teensy_usb_devices()
        if not devices:
            return "(no PJRC USB device detected)"
        dev = devices[0]
        return f"{dev.get('name', 'PJRC USB')} | vendor={dev.get('vendor', '')} product={dev.get('product', '')}"

    def _teensy_selected_port_detail(self, port: str):
        selected = str(port or "").strip()
        if not selected:
            return "(no selected port)"
        for detail in collect_serial_port_details():
            device = str(detail.get("device", "") or "").strip()
            if device == selected:
                return (
                    f"device={device} "
                    f"vid={detail.get('vid', None)} pid={detail.get('pid', None)} "
                    f"serial={detail.get('serial', '') or '(none)'} "
                    f"manufacturer={detail.get('manufacturer', '') or '(none)'} "
                    f"description={detail.get('description', '') or '(none)'}"
                )
        return f"device={selected} detail=(not found in collect_serial_port_details)"

    def _log_teensy_diagnostic_snapshot(self, port: str, title: str):
        fw = self.fw_var.get().strip()
        fw_path = TEENSY_DIR / fw if fw else None
        cli = preferred_teensy_cli()
        port_details = collect_serial_port_details()
        teensy_usb = collect_teensy_usb_devices()
        likely_ports = [
            str(item.get("device", "") or "").strip()
            for item in port_details
            if looks_like_teensy_serial_detail(item)
        ]
        self.log(f"=== {title} Diagnostic Snapshot ===")
        self.log(f"Selected Port: {port or '(none)'}")
        self.log(f"Selected Port Detail: {self._teensy_selected_port_detail(port)}")
        self.log(f"Selected MCU: {self.mcu_var.get().strip() or '(none)'}")
        self.log(f"Selected Firmware: {fw or '(none)'}")
        self.log(f"Selected Firmware Path: {fw_path if fw_path else '(none)'}")
        self.log(f"Firmware File Exists: {'yes' if fw_path and fw_path.exists() else 'no'}")
        self.log(f"Selected Baud: {self.baud_var.get().strip() or '(none)'}")
        self.log(f"Baud Order: {', '.join(str(b) for b in self._teensy_baud_candidates())}")
        self.log(f"teensy_loader_cli Path: {cli or '(missing)'}")
        self.log(f"Firmware Directory: {TEENSY_DIR}")
        self.log(f"Running From Bundle: {'yes' if hasattr(sys, '_MEIPASS') else 'no'}")
        self.log(f"Python Executable: {sys.executable}")
        self.log(f"Detected USB Identity: {self._teensy_usb_identity()}")
        self.log(f"Model Hint: {self._teensy_model_hint()}")
        self.log(f"Likely Teensy Serial Ports: {', '.join(likely_ports) if likely_ports else '(none)'}")
        self.log(f"All Serial Ports: {', '.join(serial_ports()) if serial_ports() else '(none)'}")
        self.log(f"Serial Port Detail Count: {len(port_details)}")
        for idx, detail in enumerate(port_details, 1):
            self.log(
                "Serial Detail "
                + f"{idx}: device={detail.get('device', '') or '(none)'} "
                + f"vid={detail.get('vid', None)} pid={detail.get('pid', None)} "
                + f"serial={detail.get('serial', '') or '(none)'} "
                + f"manufacturer={detail.get('manufacturer', '') or '(none)'} "
                + f"description={detail.get('description', '') or '(none)'}"
            )
        self.log(f"Detected Teensy USB Device Count: {len(teensy_usb)}")
        for idx, dev in enumerate(teensy_usb, 1):
            self.log(
                "Teensy USB "
                + f"{idx}: name={dev.get('name', '') or '(none)'} "
                + f"vendor={dev.get('vendor', '') or '(none)'} "
                + f"product={dev.get('product', '') or '(none)'} "
                + f"serial={dev.get('serial', '') or '(none)'}"
            )
        self.log("Actual Firmware On Device: unavailable from Teensy serial/USB descriptors")
        self.log("Actual Firmware Version: unavailable from Teensy serial/USB descriptors")

    def _run_led_test(self, title: str, description: str, runner):
        if serial is None:
            self.log("pyserial is missing in this runtime.")
            return
        port = self.port_var.get().strip()
        if not port:
            self.log("Select or detect a Teensy serial port first.")
            return
        teensy_usb = collect_teensy_usb_devices()
        if not teensy_usb and not self._selected_port_looks_like_teensy(port):
            self.log("Teensy LED test blocked: no PJRC/Teensy USB device is currently detected, and the selected serial port does not look like a Teensy.")
            self.log(f"Teensy LED test note: selected port is {port}")
            return
        self._log_teensy_diagnostic_snapshot(port, title)
        self.app.run_async(lambda: runner(port, title, description), on_error_message=title.lower() + " failed")

    def _chase_task(self, port: str, title: str, description: str):
        self.log(f"=== {title} ===")
        self.log(f"Port: {port}")
        self.log(f"Pattern: {description}")
        baud_candidates = self._teensy_baud_candidates()
        strip_len = 144
        brightness = 255
        colors = ((255, 0, 0), (255, 160, 0), (255, 255, 0), (0, 255, 0), (0, 160, 255), (0, 0, 255))
        used_baud = None
        last_error = None
        self.log(f"Baud order: {', '.join(str(b) for b in baud_candidates)}")
        for baud in baud_candidates:
            try:
                self.log(f"Attempting {title} at {baud} baud.")
                with serial.Serial(port=port, baudrate=baud, timeout=0.15, write_timeout=0.25) as ser_obj:
                    try:
                        ser_obj.reset_input_buffer()
                        ser_obj.reset_output_buffer()
                    except Exception:
                        pass
                    self._send_cmd(ser_obj, b"L" + self._word_be(strip_len), label=f"SET_STRIP_LEN len={strip_len}")
                    for output_index in range(6):
                        self._send_cmd(ser_obj, b"Z" + bytes([output_index, 7]) + self._word_be(strip_len), label=f"SET_OUTPUT_MODE output={output_index + 1}")
                        self._send_cmd(ser_obj, b"B" + bytes([output_index, 7, brightness]), label=f"SET_BRIGHTNESS output={output_index + 1} brightness={brightness}")
                    for output_index in range(6):
                        strip_start = output_index * strip_len
                        cr, cg, cb = colors[output_index % len(colors)]
                        for local_idx in range(strip_len):
                            self._send_cmd(ser_obj, b"C", label="CLEAR")
                            self._send_cmd(
                                ser_obj,
                                b"F" + self._word_be(strip_start + local_idx) + self._word_be(1) + bytes([cr, cg, cb]),
                                label=f"FILL output={output_index + 1} led={local_idx + 1}",
                            )
                            self._send_cmd(ser_obj, b"O", label="SHOW")
                    self._send_cmd(ser_obj, b"C", label="CLEAR")
                    self._send_cmd(ser_obj, b"O", label="SHOW")
                used_baud = baud
                break
            except Exception as exc:
                last_error = exc
                self.log(f"{title} baud {baud} failed: {type(exc).__name__}: {exc}")
        if used_baud is None:
            raise RuntimeError(str(last_error) if last_error else "No controller baud responded.")
        self._set_detect_status(True, port)
        self.log(f"{title} complete on {port} at {used_baud} baud.")

    def _pulse_task(self, port: str, title: str, description: str):
        self.log(f"=== {title} ===")
        self.log(f"Port: {port}")
        self.log(f"Pattern: {description}")
        baud_candidates = self._teensy_baud_candidates()
        strip_len = 144
        brightness = 220
        used_baud = None
        last_error = None
        self.log(f"Baud order: {', '.join(str(b) for b in baud_candidates)}")
        for baud in baud_candidates:
            try:
                self.log(f"Attempting {title} at {baud} baud.")
                with serial.Serial(port=port, baudrate=baud, timeout=0.15, write_timeout=0.25) as ser_obj:
                    try:
                        ser_obj.reset_input_buffer()
                        ser_obj.reset_output_buffer()
                    except Exception:
                        pass
                    self._send_cmd(ser_obj, b"L" + self._word_be(strip_len), label=f"SET_STRIP_LEN len={strip_len}")
                    for output_index in range(6):
                        self._send_cmd(ser_obj, b"Z" + bytes([output_index, 7]) + self._word_be(strip_len), label=f"SET_OUTPUT_MODE output={output_index + 1}")
                        self._send_cmd(ser_obj, b"B" + bytes([output_index, 7, brightness]), label=f"SET_BRIGHTNESS output={output_index + 1} brightness={brightness}")
                    for _ in range(5):
                        self._flash_all_outputs(ser_obj, 6, strip_len, bytes([255, 255, 255]))
                        time.sleep(0.2)
                        self._send_cmd(ser_obj, b"C", label="CLEAR")
                        self._send_cmd(ser_obj, b"O", label="SHOW")
                        time.sleep(0.18)
                used_baud = baud
                break
            except Exception as exc:
                last_error = exc
                self.log(f"{title} baud {baud} failed: {type(exc).__name__}: {exc}")
        if used_baud is None:
            raise RuntimeError(str(last_error) if last_error else "No controller baud responded.")
        self._set_detect_status(True, port)
        self.log(f"{title} complete on {port} at {used_baud} baud.")

    def _random_task(self, port: str, title: str, description: str):
        self.log(f"=== {title} ===")
        self.log(f"Port: {port}")
        self.log(f"Pattern: {description}")
        baud_candidates = self._teensy_baud_candidates()
        strip_len = 144
        brightness = 220
        used_baud = None
        last_error = None
        self.log(f"Baud order: {', '.join(str(b) for b in baud_candidates)}")
        for baud in baud_candidates:
            try:
                self.log(f"Attempting {title} at {baud} baud.")
                with serial.Serial(port=port, baudrate=baud, timeout=0.15, write_timeout=0.25) as ser_obj:
                    try:
                        ser_obj.reset_input_buffer()
                        ser_obj.reset_output_buffer()
                    except Exception:
                        pass
                    self._send_cmd(ser_obj, b"L" + self._word_be(strip_len), label=f"SET_STRIP_LEN len={strip_len}")
                    for output_index in range(6):
                        self._send_cmd(ser_obj, b"Z" + bytes([output_index, 7]) + self._word_be(strip_len), label=f"SET_OUTPUT_MODE output={output_index + 1}")
                        self._send_cmd(ser_obj, b"B" + bytes([output_index, 7, brightness]), label=f"SET_BRIGHTNESS output={output_index + 1} brightness={brightness}")
                    end_time = time.time() + 5.0
                    while time.time() < end_time:
                        self._send_cmd(ser_obj, b"C", label="CLEAR")
                        for output_index in range(6):
                            strip_start = output_index * strip_len
                            segment_len = random.randint(4, min(24, strip_len))
                            segment_pos = random.randint(0, strip_len - segment_len)
                            color = bytes([random.randint(0, 255), random.randint(0, 255), random.randint(0, 255)])
                            self._send_cmd(
                                ser_obj,
                                b"F" + self._word_be(strip_start + segment_pos) + self._word_be(segment_len) + color,
                                label=f"FILL output={output_index + 1} start={segment_pos + 1} len={segment_len}",
                            )
                        self._send_cmd(ser_obj, b"O", label="SHOW")
                        time.sleep(0.08)
                    self._send_cmd(ser_obj, b"C", label="CLEAR")
                    self._send_cmd(ser_obj, b"O", label="SHOW")
                used_baud = baud
                break
            except Exception as exc:
                last_error = exc
                self.log(f"{title} baud {baud} failed: {type(exc).__name__}: {exc}")
        if used_baud is None:
            raise RuntimeError(str(last_error) if last_error else "No controller baud responded.")
        self._set_detect_status(True, port)
        self.log(f"{title} complete on {port} at {used_baud} baud.")


class LEDWizTab(BaseTab):
    title = "LEDWiz"
    PRODUCT_URL = "https://groovygamegear.com/"
    DOCS_URL = "https://groovygamegear.com/webstore/index.php?main_page=product_info&cPath=82&products_id=306"

    def __init__(self, master, app, **kwargs):
        super().__init__(master, app, **kwargs)
        hero = ttk.Frame(self)
        hero.pack(fill="x")

        overview = ttk.LabelFrame(hero, text="LEDWiz Overview", padding=12)
        overview.pack(side="left", fill="both", expand=True)
        ttk.Label(
            overview,
            text=(
                "LEDWiz-compatible output boards are a long-standing virtual pinball standard for toys, flashers, and relays. "
                "Use this tab to detect compatible devices and pulse individual output ports."
            ),
            justify="left",
            wraplength=640,
        ).pack(anchor="w")
        overview_actions = ttk.Frame(overview)
        overview_actions.pack(fill="x", pady=(12, 0))
        ttk.Button(overview_actions, text="Open Vendor Site", command=lambda: self._open_url(self.PRODUCT_URL)).pack(side="left")
        ttk.Button(overview_actions, text="Open LEDWiz Docs", command=lambda: self._open_url(self.DOCS_URL)).pack(
            side="left", padx=(8, 0)
        )

        preview_box = ttk.LabelFrame(hero, text="Preview", padding=6)
        preview_box.pack(side="left", anchor="n", padx=(10, 0))
        self.preview_canvas = tk.Canvas(
            preview_box,
            width=280,
            height=170,
            bg="#20252b",
            highlightthickness=1,
            highlightbackground="#4c5562",
        )
        self.preview_canvas.pack()

        top_row = ttk.Frame(self)
        top_row.pack(fill="x", pady=(10, 10))

        top = ttk.LabelFrame(top_row, text="LEDWiz Detection", padding=8)
        top.pack(side="left", fill="x", expand=True)

        self.detect_status_var = tk.StringVar(value="Not Detected")
        self.device_var = tk.StringVar()
        self.detected_devices = []
        self.ledwiz_profile_initialized = False

        ttk.Label(top, text="Detect LEDWiz-compatible USB devices.").pack(anchor="w", pady=(0, 8))

        btns = ttk.Frame(top)
        btns.pack(fill="x")
        ttk.Button(btns, text="Detect", command=self.detect_device).pack(side="left")

        self.device_combo = ttk.Combobox(top, textvariable=self.device_var, state="readonly")
        self.device_combo.pack(fill="x", pady=(8, 0))

        status = ttk.Frame(top)
        status.pack(fill="x", pady=(8, 0))
        ttk.Label(status, text="Status:").pack(side="left")
        self.detect_status_label = ttk.Label(status, textvariable=self.detect_status_var)
        self.detect_status_label.pack(side="left", padx=(8, 0))
        self._set_detect_status(False)

        self._load_ledwiz_preview()

        test_box = ttk.LabelFrame(self, text="Output Test (32 Ports)", padding=8)
        test_box.pack(fill="x", expand=False, pady=(10, 0))
        pulse_row = ttk.Frame(test_box)
        pulse_row.pack(fill="x", pady=(0, 8))
        ttk.Label(pulse_row, text="Pulse (ms)").pack(side="left")
        self.pulse_ms = tk.Spinbox(pulse_row, from_=20, to=5000, width=8)
        self.pulse_ms.delete(0, "end")
        self.pulse_ms.insert(0, "350")
        self.pulse_ms.pack(side="left", padx=(8, 0))
        self.ledwiz_port_buttons = []
        for row_idx in range(4):
            row = ttk.Frame(test_box)
            row.pack(fill="x", pady=2)
            for col_idx in range(8):
                port = row_idx * 8 + col_idx + 1
                btn = tk.Button(
                    row,
                    text=f"Port {port}",
                    width=8,
                    command=lambda n=port: self._pulse_port(n),
                )
                btn.pack(side="left", padx=2)
                self.ledwiz_port_buttons.append(btn)

        info = ttk.LabelFrame(self, text="LEDWiz Info", padding=8)
        info.pack(fill="x", expand=False, pady=(10, 0))
        self.info = tk.Text(info, height=5, wrap="word")
        self.info.pack(fill="x", expand=False)

    def detect_device(self):
        devices = collect_usb_devices_by_tokens(["fafa:00f0", "led-wiz", "ledwiz", "groovy game gear", "ggg"])
        self.info.delete("1.0", "end")
        if devices:
            self.detected_devices = devices
            labels = [
                f"{dev['name']} [{dev['vendor']}:{dev['product']}]"
                for dev in devices
            ]
            self.device_combo["values"] = labels
            self.device_var.set(labels[0])
            self.info.insert(
                "1.0",
                "\n".join(
                    f"{idx}. {dev['name']} | vendor={dev['vendor']} product={dev['product']}"
                    for idx, dev in enumerate(devices, 1)
                ),
            )
            self._set_detect_status(True, f"{len(devices)} device(s)")
            self.log(f"LEDWiz detect: found {len(devices)} device(s).")
        else:
            self.detected_devices = []
            self.device_combo["values"] = ()
            self.device_var.set("")
            self.info.insert("1.0", "No LEDWiz device found in lsusb output.")
            self._set_detect_status(False)
            self.log("LEDWiz detect: no device found.")

    def refresh(self):
        self.detect_device()

    def _set_detect_status(self, detected: bool, text: str = ""):
        if detected:
            self.detect_status_var.set(f"Detected: {text}" if text else "Detected")
            self.detect_status_label.configure(foreground="#0a7a0a")
        else:
            self.detect_status_var.set("Not Detected")
            self.detect_status_label.configure(foreground="#a00000")

    def _load_ledwiz_preview(self):
        image_path = asset_path("LEDWiz.png")
        c = self.preview_canvas
        c.delete("all")
        if image_path.exists():
            try:
                image = tk.PhotoImage(file=str(image_path))
                width = max(image.width(), 1)
                height = max(image.height(), 1)
                scale = max((width + 279) // 280, (height + 159) // 160, 1)
                if scale > 1:
                    image = image.subsample(scale, scale)
                self.preview_image = image
                c.create_image(140, 85, image=image)
                return
            except Exception:
                pass
        c.create_rectangle(12, 16, 268, 154, fill="#1a8f51", outline="#9fd7b8", width=2)
        c.create_text(140, 32, text="LEDWiz", fill="white", font=("TkDefaultFont", 16, "bold"))
        for row_idx in range(4):
            for col_idx in range(8):
                x0 = 28 + col_idx * 28
                y0 = 52 + row_idx * 22
                c.create_rectangle(x0, y0, x0 + 20, y0 + 12, fill="#f2c84b", outline="#6b550b")
        c.create_text(140, 140, text="32 output ports", fill="#e8f1ea", font=("TkDefaultFont", 10))

    def _selected_ledwiz_device(self):
        idx = self.device_combo.current()
        if idx < 0 and self.detected_devices:
            return self.detected_devices[0]
        if 0 <= idx < len(self.detected_devices):
            return self.detected_devices[idx]
        return None

    def _find_ledwiz_hidraw_path(self, selected):
        vendor = str(selected.get("vendor", "") or "").lower().replace("0x", "")
        product = str(selected.get("product", "") or "").lower().replace("0x", "")
        for sys_hidraw in sorted(Path("/sys/class/hidraw").glob("hidraw*")):
            uevent = sys_hidraw / "device" / "uevent"
            try:
                text = uevent.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            hid_id = ""
            for line in text.splitlines():
                if line.startswith("HID_ID="):
                    hid_id = line.split("=", 1)[1].strip()
                    break
            match = re.match(r"^[0-9A-Fa-f]{4}:([0-9A-Fa-f]{8}):([0-9A-Fa-f]{8})$", hid_id)
            if not match:
                continue
            vid = f"{int(match.group(1), 16) & 0xFFFF:04x}"
            pid = f"{int(match.group(2), 16) & 0xFFFF:04x}"
            if vid == vendor and pid == product:
                return f"/dev/{sys_hidraw.name}"
        raise RuntimeError("No matching Linux hidraw device found for selected LEDWiz.")

    def _send_ledwiz_state_mask(self, mask32: int):
        selected = self._selected_ledwiz_device()
        if not selected:
            raise RuntimeError("No LEDWiz USB device selected. Click Detect first.")
        hidraw_path = self._find_ledwiz_hidraw_path(selected)
        b0 = mask32 & 0xFF
        b1 = (mask32 >> 8) & 0xFF
        b2 = (mask32 >> 16) & 0xFF
        b3 = (mask32 >> 24) & 0xFF
        pba_reports = [bytes([0x00] + ([49] * 8)) for _ in range(4)]
        sba_report = bytes([0x00, 0x40, b0, b1, b2, b3, 0x00, 0x00, 0x00])
        fd = os.open(hidraw_path, os.O_RDWR)
        try:
            if not self.ledwiz_profile_initialized:
                for report in pba_reports:
                    os.write(fd, report)
                self.ledwiz_profile_initialized = True
            os.write(fd, sba_report)
        finally:
            os.close(fd)

    def _pulse_port(self, port: int):
        selected = self._selected_ledwiz_device()
        if not selected:
            self.log("Select or detect an LEDWiz device first.")
            return
        try:
            pulse_ms = max(20, int(str(self.pulse_ms.get()).strip() or "350"))
        except Exception:
            pulse_ms = 350
        button = self.ledwiz_port_buttons[port - 1]

        def task():
            original_bg = button.cget("bg")
            original_fg = button.cget("fg")
            try:
                button.configure(bg="#1f7a1f", fg="white", activebackground="#2b9b2b")
                self._send_ledwiz_state_mask(1 << (port - 1))
                time.sleep(pulse_ms / 1000.0)
                self._send_ledwiz_state_mask(0)
                self.log(f"LEDWiz port {port} pulsed for {pulse_ms} ms.")
            finally:
                button.configure(bg=original_bg, fg=original_fg, activebackground=original_bg)

        self.app.run_async(task, on_error_message=f"LEDWiz port {port} test failed")


class PinscapeTab(BaseTab):
    title = "KL25Z"
    PRODUCT_URL = "http://mjrnet.org/pinscape/swversions.php"
    DOCS_URL = "https://github.com/mjrgh/Pinscape_Controller/#ReadmeTop"

    def __init__(self, master, app, **kwargs):
        super().__init__(master, app, **kwargs)
        self.detect_status_var = tk.StringVar(value="Not Detected")
        self.config_summary_var = tk.StringVar(value="Config: (none loaded)")
        self.device_var = tk.StringVar()
        self.pulse_ms_var = tk.StringVar(value="250")
        self.port_count_var = tk.StringVar(value="73")
        self.input_status_var = tk.StringVar(value="Not running")
        self.bind_status_var = tk.StringVar(value="Binding: off")
        self.plunger_axis_var = tk.StringVar(value="Axis 3 (default Z)")
        self.axis_status_var = tk.StringVar(value="Axes: (not running)")
        self.preview_image = None
        self.port_buttons = []
        self.output_role_vars = []
        self.output_role_combos = []
        self.input_buttons = []
        self.input_role_vars = []
        self.input_role_combos = []
        self.input_assignments = {}
        self.output_assignments = {}
        self.binding_active = False
        self.binding_index = 0
        self.binding_roles = []
        self.detected_devices = []
        self.js_fd = None
        self.js_path = ""
        self.event_fd = None
        self.event_path = ""
        self.js_axes = 0
        self.js_buttons = 0
        self.js_axis_values = []
        self.js_button_values = []
        self.event_button_map = {}
        self.input_after_id = None
        self.input_debug_events_left = 12
        self.plunger_axis_min = 0
        self.plunger_axis_max = 0
        self.plunger_rest_value = None
        self.plunger_max_delta = 0
        self.output_popup = None
        self.output_popup_canvas = None
        self.output_popup_inner = None
        self.input_popup = None
        self.input_popup_canvas = None
        self.input_popup_inner = None
        self._persistent_config_path = Path(__file__).resolve().parents[1] / "kl25z.config.json"

        hero = ttk.Frame(self)
        hero.pack(fill="x")

        overview = ttk.LabelFrame(hero, text="KL25Z Overview", padding=12)
        overview.pack(side="left", fill="both", expand=True)
        ttk.Label(
            overview,
            text=(
                "Pinscape KL25Z controllers combine button input, plunger support, and output control in a single cabinet board. "
                "Use this tab to detect the controller, inspect configuration, and test outputs and inputs."
            ),
            justify="left",
            wraplength=640,
        ).pack(anchor="w")
        overview_actions = ttk.Frame(overview)
        overview_actions.pack(fill="x", pady=(12, 0))
        ttk.Button(overview_actions, text="Open Build Guide", command=lambda: self._open_url(self.PRODUCT_URL)).pack(side="left")
        ttk.Button(overview_actions, text="Open Pinscape Docs", command=lambda: self._open_url(self.DOCS_URL)).pack(
            side="left", padx=(8, 0)
        )

        preview_box = ttk.LabelFrame(hero, text="Preview", padding=6)
        preview_box.pack(side="left", anchor="n", padx=(10, 0))
        self.preview_canvas = tk.Canvas(
            preview_box,
            width=280,
            height=170,
            bg="#20252b",
            highlightthickness=1,
            highlightbackground="#4c5562",
        )
        self.preview_canvas.pack()

        top_row = ttk.Frame(self)
        top_row.pack(fill="x", pady=(10, 0))

        detect_box = ttk.LabelFrame(top_row, text="KL25Z USB Detection", padding=8)
        detect_box.pack(side="left", fill="x", expand=True)

        btns = ttk.Frame(detect_box)
        btns.pack(fill="x")
        ttk.Button(btns, text="Detect Pinscape USB", command=self.refresh).pack(side="left")
        ttk.Button(btns, text="Read Pinscape Info", command=self.read_info).pack(side="left", padx=(8, 0))
        ttk.Button(btns, text="Create Udev Rule", command=self.create_udev_rule).pack(side="left", padx=(8, 0))
        status_row = ttk.Frame(detect_box)
        status_row.pack(fill="x", pady=(8, 0))
        ttk.Label(status_row, text="Status:").pack(side="left")
        self.detect_status_label = ttk.Label(status_row, textvariable=self.detect_status_var)
        self.detect_status_label.pack(side="left", padx=(8, 0))
        self._set_detect_status(False)

        self.device_combo = ttk.Combobox(detect_box, textvariable=self.device_var, state="readonly")
        self.device_combo.pack(fill="x", pady=(8, 0))

        ttk.Label(detect_box, textvariable=self.config_summary_var, foreground="#666666", wraplength=680, justify="left").pack(
            anchor="w", pady=(8, 0)
        )

        self.info = tk.Text(detect_box, height=8, wrap="word")
        self.info.pack(fill="x", pady=(8, 0))
        self.info.insert("1.0", "Pinscape info: click Detect Pinscape USB, then Read Pinscape Info.")

        self._load_preview()

        middle = ttk.Frame(self)
        middle.pack(fill="both", expand=True, pady=(10, 0))

        output_box = ttk.LabelFrame(middle, text="Output Test", padding=8)
        output_box.pack(side="left", fill="both", expand=True)

        output_controls = ttk.Frame(output_box)
        output_controls.pack(fill="x")
        ttk.Label(output_controls, text="Pulse (ms)").pack(side="left")
        ttk.Spinbox(output_controls, from_=20, to=5000, textvariable=self.pulse_ms_var, width=8).pack(side="left", padx=(8, 12))
        ttk.Label(output_controls, text="Ports").pack(side="left")
        ttk.Spinbox(output_controls, from_=1, to=128, textvariable=self.port_count_var, width=6, command=self._refresh_port_buttons).pack(
            side="left", padx=(8, 12)
        )
        ttk.Button(output_controls, text="Open Output Test", command=self._show_output_popup).pack(side="left")
        ttk.Button(output_controls, text="Save input/output assignments", command=self._save_config).pack(side="left", padx=(8, 0))
        ttk.Button(output_controls, text="Load Pinscape Config", command=self._load_config).pack(side="left", padx=(8, 0))
        ttk.Button(output_controls, text="Flash Config", command=self._flash_config).pack(side="left", padx=(8, 0))
        ttk.Button(output_controls, text="Flash Firmware", command=self._flash_firmware).pack(side="left", padx=(8, 0))
        ttk.Label(
            output_box,
            text="Open Output Test to pulse ports and assign output types in a larger dedicated window.",
            foreground="#666666",
            wraplength=520,
            justify="left",
        ).pack(anchor="w", pady=(10, 0))

        input_box = ttk.LabelFrame(middle, text="Input Tester", padding=8)
        input_box.pack(side="left", fill="both", expand=True, padx=(10, 0))

        input_row = ttk.Frame(input_box)
        input_row.pack(fill="x")
        ttk.Button(input_row, text="Open Button Tester", command=self._show_input_popup).pack(side="left")
        ttk.Button(input_row, text="Bind Buttons", command=self._bind_buttons).pack(side="left", padx=(8, 0))
        ttk.Label(input_row, textvariable=self.input_status_var).pack(side="left", padx=(8, 0))
        ttk.Label(input_row, text="Plunger Axis").pack(side="left", padx=(12, 0))
        self.plunger_axis_combo = ttk.Combobox(
            input_row,
            textvariable=self.plunger_axis_var,
            state="readonly",
            values=("Axis 1", "Axis 2", "Axis 3 (default Z)", "Axis 4", "Axis 5", "Axis 6"),
            width=18,
        )
        self.plunger_axis_combo.pack(side="left", padx=(8, 0))

        ttk.Label(input_box, textvariable=self.bind_status_var, foreground="#666666", wraplength=520, justify="left").pack(
            anchor="w", pady=(8, 0)
        )

        plunger_row = ttk.Frame(input_box)
        plunger_row.pack(fill="x", pady=(8, 0))
        ttk.Label(plunger_row, text="Plunger Pull").pack(side="left")
        self.plunger_bar = ttk.Progressbar(plunger_row, maximum=100, value=0)
        self.plunger_bar.pack(side="left", fill="x", expand=True, padx=(8, 8))
        self.plunger_value_label = ttk.Label(plunger_row, text="0%")
        self.plunger_value_label.pack(side="left")

        ttk.Label(input_box, textvariable=self.axis_status_var, foreground="#666666", wraplength=520, justify="left").pack(
            anchor="w", pady=(8, 0)
        )
        ttk.Label(
            input_box,
            text="Open Button Tester to start live input detection and see the button list with assignment dropdowns in a larger dedicated window.",
            foreground="#666666",
            wraplength=520,
            justify="left",
        ).pack(anchor="w", pady=(10, 0))
        self._load_persistent_config()

    def refresh(self):
        devices = [
            dev
            for dev in collect_usb_devices_by_tokens(["pinscape", "1209:eaea", "fafa:"])
            if self._looks_like_kl25z_device(dev)
        ]
        hid_matches = [dev for dev in self._collect_hid_devices_linux() if self._looks_like_kl25z_device(dev)]
        for dev in hid_matches:
            path = str(dev.get("path", "")).strip()
            if not path:
                continue
            if any(str(existing.get("path", "")).strip() == path for existing in devices):
                continue
            devices.append(dev)
        if sys.platform.startswith("linux"):
            for dev in devices:
                dev["joystick_path"] = self._match_linux_joystick(dev)
                dev["event_path"] = self._match_linux_event(dev)
        self.detected_devices = devices
        labels = [self._device_label(dev) for dev in devices]
        self.device_combo["values"] = labels
        if labels:
            self.device_combo.current(0)
            self._set_detect_status(True, f"{len(labels)} device(s)")
        else:
            self._set_detect_status(False)
        self.info.delete("1.0", "end")
        if devices:
            self.info.insert("1.0", "\n\n".join(self._info_lines(dev) for dev in devices))
        else:
            self.info.insert("1.0", "No Pinscape KL25Z USB device found.")
        self.log(f"Pinscape scan found {len(devices)} matching USB line(s).")

    def read_info(self):
        selection = self._selected_device()
        self.info.delete("1.0", "end")
        if not selection:
            self.info.insert("1.0", "No Pinscape device selected.")
            self.log("Read Pinscape Info requested with no selected device.")
            return
        self.info.insert("1.0", f"{self._info_lines(selection)}\n\n")
        self.info.insert("end", "hidraw devices:\n")
        self.info.insert("end", ("\n".join(hidraw_devices()) or "(none)") + "\n\n")
        self.info.insert("end", "joystick devices:\n")
        self.info.insert("end", ("\n".join(joystick_devices()) or "(none)") + "\n")
        self.config_summary_var.set("Config: detection/info loaded. KL25Z mapping import not fully ported yet.")
        self.log("Read Pinscape Info completed in Tk app.")

    def _set_detect_status(self, detected: bool, detail: str = ""):
        if detected:
            self.detect_status_var.set(f"Detected: {detail}" if detail else "Detected")
            self.detect_status_label.configure(foreground="#0a7a0a")
        else:
            self.detect_status_var.set("Not Detected")
            self.detect_status_label.configure(foreground="#a00000")

    def _load_preview(self):
        image_path = asset_path("kl25z.png")
        c = self.preview_canvas
        c.delete("all")
        if not image_path.exists():
            c.create_text(140, 85, text="KL25Z\npreview", fill="#f0f3f7", font=("TkDefaultFont", 12, "bold"))
            return
        try:
            image = tk.PhotoImage(file=str(image_path))
            width = max(image.width(), 1)
            height = max(image.height(), 1)
            scale = max((width + 279) // 280, (height + 159) // 160, 1)
            if scale > 1:
                image = image.subsample(scale, scale)
            self.preview_image = image
            c.create_image(140, 85, image=image)
        except Exception:
            c.create_text(140, 85, text="KL25Z\npreview", fill="#f0f3f7", font=("TkDefaultFont", 12, "bold"))

    def _refresh_port_buttons(self):
        if self.output_popup_inner is None:
            return
        for child in self.output_popup_inner.winfo_children():
            child.destroy()
        self.port_buttons = []
        self.output_role_vars = []
        self.output_role_combos = []
        try:
            count = max(1, min(128, int(self.port_count_var.get().strip() or "73")))
        except Exception:
            count = 73
        columns = 4
        for index in range(count):
            port = index + 1
            wrap = ttk.Frame(self.output_popup_inner)
            wrap.grid(row=index // columns, column=index % columns, padx=6, pady=6, sticky="ew")
            wrap.grid_columnconfigure(0, weight=1)
            btn = tk.Button(wrap, text=f"Port {port}", width=14, command=lambda p=port: self._pulse_port(p))
            btn.grid(row=0, column=0, sticky="ew")
            role_var = tk.StringVar(value=self.output_assignments.get(port, ""))
            combo = ttk.Combobox(wrap, textvariable=role_var, state="readonly", values=PINSCAPE_OUTPUT_CHOICES, width=22)
            combo.grid(row=1, column=0, sticky="ew", pady=(4, 0))
            combo.bind("<<ComboboxSelected>>", lambda _e, n=port, var=role_var: self._set_output_assignment(n, var.get()))
            self.port_buttons.append(btn)
            self.output_role_vars.append(role_var)
            self.output_role_combos.append(combo)
        for col in range(columns):
            self.output_popup_inner.grid_columnconfigure(col, weight=1)

    def _pulse_port(self, port: int):
        pulse_ms = 250
        with contextlib.suppress(Exception):
            pulse_ms = max(20, min(5000, int(self.pulse_ms_var.get().strip() or "250")))
        if 1 <= port <= len(self.port_buttons):
            btn = self.port_buttons[port - 1]
            btn.configure(bg="#16a34a", fg="#03140a")
            self.after(pulse_ms, lambda b=btn: b.configure(bg="#d9d9d9", fg="#000000"))

        def task():
            try:
                self._send_port_state(port, 1)
                time.sleep(pulse_ms / 1000.0)
                self._send_port_state(port, 0)
                self.log(f"KL25Z output test requested for port {port} ({pulse_ms} ms).")
            except Exception as exc:
                self.log(f"KL25Z output test failed on port {port}: {exc}")
                self.after(
                    0,
                    lambda: messagebox.showwarning("KL25Z Output Test", f"Failed to pulse KL25Z port {port}.\n\n{exc}"),
                )

        self.app.run_async(task, on_error_message=f"KL25Z output test failed for port {port}")

    def _build_input_rows(self):
        if self.input_popup_inner is None:
            return
        for child in self.input_popup_inner.winfo_children():
            child.destroy()
        self.input_buttons = []
        self.input_role_vars = []
        self.input_role_combos = []
        columns = 2
        count = max(0, int(self.js_buttons or 0))
        if count <= 0:
            count = 24
        for index in range(count):
            wrap = ttk.Frame(self.input_popup_inner)
            wrap.grid(row=index // columns, column=index % columns, padx=4, pady=4, sticky="ew")
            wrap.grid_columnconfigure(0, weight=1)
            btn = tk.Button(
                wrap,
                text=f"Button {index + 1:02d}: OFF",
                width=28,
                state="disabled",
                disabledforeground="#222222",
                bg="#d9d9d9",
                relief="raised",
                anchor="w",
            )
            btn.grid(row=0, column=0, sticky="ew")
            role_var = tk.StringVar(value=self.input_assignments.get(index + 1, ""))
            combo = ttk.Combobox(wrap, textvariable=role_var, state="readonly", values=PINSCAPE_ROLE_CHOICES, width=18)
            combo.grid(row=1, column=0, sticky="ew", pady=(4, 0))
            combo.bind("<<ComboboxSelected>>", lambda _e, n=index + 1, var=role_var: self._set_input_assignment(n, var.get()))
            self.input_buttons.append(btn)
            self.input_role_vars.append(role_var)
            self.input_role_combos.append(combo)
        for col in range(columns):
            self.input_popup_inner.grid_columnconfigure(col, weight=1)

    def _toggle_input_test(self):
        if self.input_after_id is not None:
            self._stop_input_test()
            return
        try:
            self._start_input_test()
        except Exception as exc:
            self.log(f"KL25Z input test failed to start: {exc}")
            messagebox.showwarning("KL25Z Input Test", f"Failed to start KL25Z input test.\n\n{exc}")

    def _bind_buttons(self):
        if self.binding_active:
            self._stop_binding_walkthrough(completed=False)
            return
        if self.input_after_id is None:
            try:
                self._start_input_test()
            except Exception as exc:
                messagebox.showwarning("Bind Buttons", f"Failed to start KL25Z input test.\n\n{exc}")
                return
        self.binding_roles = [role for role in PINSCAPE_ROLE_CHOICES if role]
        self.binding_index = 0
        self.binding_active = True
        self.bind_status_var.set("Binding active.")
        self._advance_binding_prompt()

    def _current_config_payload(self):
        return {
            "version": 1,
            "port_count": max(1, min(128, int(self.port_count_var.get().strip() or "73"))),
            "pulse_ms": max(20, min(5000, int(self.pulse_ms_var.get().strip() or "250"))),
            "input_assignments": {str(k): v for k, v in sorted(self.input_assignments.items()) if str(v).strip()},
            "output_assignments": {str(k): v for k, v in sorted(self.output_assignments.items()) if str(v).strip()},
        }

    def _apply_config_payload(self, payload, summary_name="(loaded)"):
        if not isinstance(payload, dict):
            raise RuntimeError("Config file must contain a JSON object.")
        self.port_count_var.set(str(max(1, min(128, int(payload.get("port_count", 73) or 73)))))
        self.pulse_ms_var.set(str(max(20, min(5000, int(payload.get("pulse_ms", 250) or 250)))))
        self.input_assignments = {
            int(k): str(v).strip()
            for k, v in dict(payload.get("input_assignments", {}) or {}).items()
            if str(v).strip()
        }
        self.output_assignments = {
            int(k): str(v).strip()
            for k, v in dict(payload.get("output_assignments", {}) or {}).items()
            if str(v).strip()
        }
        self._refresh_port_buttons()
        self._build_input_rows()
        self.config_summary_var.set(f"Config: {summary_name}")

    def _persist_current_config(self):
        payload = self._current_config_payload()
        self._persistent_config_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    def _load_persistent_config(self):
        path = self._persistent_config_path
        if not path.exists():
            return
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            self._apply_config_payload(payload, path.name)
        except Exception as exc:
            self.log(f"KL25Z persistent config load skipped: {exc}")

    def _save_config(self):
        path = filedialog.asksaveasfilename(
            title="Save Pinscape Config",
            defaultextension=".json",
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
        )
        if not path:
            return
        payload = self._current_config_payload()
        Path(path).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        self._persist_current_config()
        self.config_summary_var.set(f"Config: {Path(path).name}")
        self.log(f"KL25Z config saved: {path}")

    def _load_config(self):
        path = filedialog.askopenfilename(
            title="Load Pinscape Config",
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            raw = Path(path).read_text(encoding="utf-8")
            payload = json.loads(raw)
            self._apply_config_payload(payload, Path(path).name)
            self._persist_current_config()
            self.log(f"KL25Z config loaded: {path}")
        except Exception as exc:
            messagebox.showwarning("Load Pinscape Config", f"Failed to load KL25Z config.\n\n{exc}")

    def _flash_config(self):
        if not self.detected_devices:
            messagebox.showinfo("Flash Config", "Detect and select a KL25Z device first.")
            return
        if not messagebox.askyesno(
            "Flash Config",
            "Flash the current KL25Z button mappings to the selected controller?\n\n"
            "Keep the joystick/runtime USB port connected.",
        ):
            return

        def task():
            count = max(len(self.input_role_vars), max(self.input_assignments.keys(), default=0))
            if count <= 0:
                raise RuntimeError("No KL25Z button mappings are available to flash.")
            written = 0
            for button_num in range(1, count + 1):
                current = self._read_config_var_linux(254, button_num)
                while len(current) < 5:
                    current.append(0)
                pin = int(current[0]) if len(current) > 0 else 255
                flags = int(current[3]) if len(current) > 3 else 0
                ir_cmd = int(current[4]) if len(current) > 4 else 0
                role = self.input_assignments.get(button_num, "")
                if role == "Night Mode":
                    keytype, keycode = 0, 0
                else:
                    keytype, keycode = self._role_to_binding(role)
                report = bytes([0x00, 66, 254, button_num & 0xFF, pin & 0xFF, keytype & 0xFF, keycode & 0xFF, flags & 0xFF, ir_cmd & 0xFF])
                self._send_control_report(report)
                written += 1
                if written <= 8 or written == count or (written % 16) == 0:
                    self.log(f"KL25Z flash: sent config report {written}/{count}")
                time.sleep(0.01)
            self._send_control_report(bytes([0x00, 65, 6, 1, 0, 0, 0, 0, 0]))
            self.log(f"KL25Z flash: saved config to controller and requested reboot ({written} reports).")
            self.after(0, lambda: messagebox.showinfo("Flash Successful", "KL25Z config sent successfully."))

        self.app.run_async(task, on_error_message="KL25Z flash failed")

    def _flash_firmware(self):
        messagebox.showinfo(
            "Flash Firmware",
            "KL25Z firmware flashing is not ported yet in Tk.\n\nUse the original app for the KL25Z firmware workflow for now.",
        )
        self.log("KL25Z flash firmware requested.")

    def create_udev_rule(self):
        selection = self.device_combo.get().strip()
        if not selection:
            messagebox.showwarning("Create Udev Rule", "Detect and select a KL25Z device first.")
            return
        messagebox.showinfo(
            "Create Udev Rule",
            "KL25Z udev rule creation is not ported yet in Tk.\n\nUse the original app for the two-step runtime/programming rule flow.",
        )
        self.log("KL25Z udev rule requested.")

    def _looks_like_kl25z_device(self, dev):
        name = (dev.get("name", "") or "").lower()
        vendor = str(dev.get("vendor", "") or "").lower()
        product = str(dev.get("product", "") or "").lower()
        haystack = f"{name} {vendor} {product}"
        if vendor == "0x1209" and product == "0xeaea":
            return True
        if "pinscape" in haystack and "pico" not in haystack:
            return True
        if vendor == "0xfafa" and "pinscape" in haystack:
            return True
        return False

    def _selected_device(self):
        idx = self.device_combo.current()
        if 0 <= idx < len(self.detected_devices):
            return self.detected_devices[idx]
        return self.detected_devices[0] if self.detected_devices else None

    def _device_label(self, dev):
        name = dev.get("name", "Unknown")
        vendor = str(dev.get("vendor", "unknown"))
        product = str(dev.get("product", "unknown"))
        return f"{name} [{vendor}:{product}]"

    def _info_lines(self, dev):
        return "\n".join(
            [
                self._device_label(dev),
                f"Path: {dev.get('path', 'Unknown')}",
                f"Vendor: {dev.get('vendor', 'Unknown')}",
                f"Product: {dev.get('product', 'Unknown')}",
                f"Serial: {dev.get('serial', 'Unknown')}",
            ]
        )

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
            try:
                resolved = dev_dir.resolve()
            except Exception:
                resolved = dev_dir
            out.append(
                {
                    "path": devnode,
                    "name": name,
                    "serial": uniq or "Unknown",
                    "vendor": f"0x{vendor.lower()}" if vendor else "Unknown",
                    "product": f"0x{product.lower()}" if product else "Unknown",
                    "sysfs_path": str(resolved),
                }
            )
        return out

    def _collect_linux_event_devices(self):
        if not sys.platform.startswith("linux"):
            return []
        out = []
        for devnode in sorted(glob.glob("/dev/input/event*")):
            base = Path(devnode)
            dev_dir = Path("/sys/class/input") / base.name / "device"
            name = ""
            for path in (dev_dir / "name", dev_dir / "device" / "name"):
                with contextlib.suppress(Exception):
                    txt = path.read_text(encoding="utf-8", errors="ignore").strip()
                    if txt:
                        name = txt
                        break
            try:
                resolved = dev_dir.resolve()
            except Exception:
                resolved = dev_dir
            out.append({"path": devnode, "name": name or base.name, "sysfs_path": str(resolved)})
        return out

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
            out.append(
                {
                    "name": fields.get("HID_NAME", "HID Device") or "HID Device",
                    "vendor": f"0x{vid:04x}",
                    "product": f"0x{pid:04x}",
                    "serial": fields.get("HID_UNIQ", "") or "Unknown",
                    "path": f"/dev/{Path(hidraw).name}",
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

    def _match_linux_joystick(self, selected=None):
        selected = selected or self._selected_device()
        if not selected:
            return ""
        vid = normalize_usb_id_token(selected.get("vendor", ""))
        pid = normalize_usb_id_token(selected.get("product", ""))
        serial = serial_norm(selected.get("serial", ""))
        name = (selected.get("name", "") or "").strip().lower()
        candidates = self._collect_linux_joystick_devices()
        parent_hint = self._linux_usb_device_key(selected.get("sysfs_path", ""))

        if parent_hint:
            for cand in candidates:
                if self._linux_usb_device_key(cand.get("sysfs_path", "")) == parent_hint:
                    return cand.get("path", "")

        for cand in candidates:
            if vid and vid != "unknown" and normalize_usb_id_token(cand.get("vendor", "")) != vid:
                continue
            if pid and pid != "unknown" and normalize_usb_id_token(cand.get("product", "")) != pid:
                continue
            cserial = serial_norm(cand.get("serial", ""))
            if serial and serial != "unknown" and cserial and cserial == serial:
                return cand.get("path", "")

        for cand in candidates:
            cname = (cand.get("name", "") or "").strip().lower()
            if "pinscape" in cname and "pico" not in cname and ("pinscape" in name or not name):
                return cand.get("path", "")

        for cand in candidates:
            cname = (cand.get("name", "") or "").strip().lower()
            if "pinscape" in cname and "pico" not in cname:
                return cand.get("path", "")
        return ""

    def _match_linux_event(self, selected=None):
        selected = selected or self._selected_device()
        if not selected:
            return ""
        parent_hint = self._linux_usb_device_key(selected.get("sysfs_path", ""))
        js_path = str(selected.get("joystick_path", "") or "").strip()
        js_sysfs = ""
        if js_path.startswith("/dev/input/js"):
            js_name = Path(js_path).name
            js_sys = Path("/sys/class/input") / js_name / "device"
            if js_sys.exists():
                with contextlib.suppress(Exception):
                    js_sysfs = str(js_sys.resolve())
                if not parent_hint:
                    parent_hint = self._linux_usb_device_key(js_sysfs)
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

    def _open_selected_hidraw(self):
        selected = self._selected_device()
        if not selected:
            raise RuntimeError("No KL25Z device selected. Click Detect first.")
        preferred = str(selected.get("path", "") or "").strip()
        if preferred.startswith("/dev/hidraw") and os.path.exists(preferred):
            return preferred
        vid = str(selected.get("vendor", "") or "").lower()
        pid = str(selected.get("product", "") or "").lower()
        for dev in self._collect_hid_devices_linux():
            if vid and vid != "unknown" and str(dev.get("vendor", "")).lower() != vid:
                continue
            if pid and pid != "unknown" and str(dev.get("product", "")).lower() != pid:
                continue
            path = str(dev.get("path", "")).strip()
            if path.startswith("/dev/hidraw") and os.path.exists(path):
                return path
        raise RuntimeError("No matching Linux hidraw device found for selected KL25Z.")

    def _js_ioctl_byte(self, fd: int, request: int):
        buf = array("B", [0])
        fcntl.ioctl(fd, request, buf, True)
        return int(buf[0])

    def _close_input_handles(self):
        if self.js_fd is not None:
            with contextlib.suppress(Exception):
                os.close(self.js_fd)
        if self.event_fd is not None:
            with contextlib.suppress(Exception):
                os.close(self.event_fd)
        self.js_fd = None
        self.js_path = ""
        self.event_fd = None
        self.event_path = ""
        self.js_axes = 0
        self.js_buttons = 0
        self.js_axis_values = []
        self.js_button_values = []
        self.event_button_map = {}
        self.input_debug_events_left = 0
        self.plunger_axis_min = 0
        self.plunger_axis_max = 0
        self.plunger_rest_value = None
        self.plunger_max_delta = 0

    def _open_selected_joystick(self):
        if not sys.platform.startswith("linux"):
            raise RuntimeError("KL25Z input test currently supports Linux only.")
        selected = self._selected_device()
        path = str((selected or {}).get("joystick_path", "") or "").strip()
        if not path:
            path = self._match_linux_joystick(selected)
        if not path or not os.path.exists(path):
            raise RuntimeError("No Linux joystick device matched the selected KL25Z controller.")
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        axes = self._js_ioctl_byte(fd, 0x80016A11)
        buttons = self._js_ioctl_byte(fd, 0x80016A12)
        return fd, path, axes, buttons

    def _open_selected_event(self):
        if not sys.platform.startswith("linux"):
            raise RuntimeError("KL25Z input test currently supports Linux only.")
        selected = self._selected_device()
        path = str((selected or {}).get("event_path", "") or "").strip()
        if not path:
            path = self._match_linux_event(selected)
        if not path or not os.path.exists(path):
            raise RuntimeError("No Linux event device matched the selected KL25Z controller.")
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        return fd, path

    def _start_input_test(self):
        self._close_input_handles()
        js_error = None
        try:
            self.js_fd, self.js_path, axes, buttons = self._open_selected_joystick()
        except Exception as exc:
            js_error = exc
            self.js_fd, self.js_path, axes, buttons = None, "", 0, 0
        event_error = None
        try:
            self.event_fd, self.event_path = self._open_selected_event()
        except Exception as exc:
            event_error = exc
            self.event_fd, self.event_path = None, ""
        if self.js_fd is None and self.event_fd is None:
            raise RuntimeError(str(js_error or event_error or "No Linux input interface matched the selected KL25Z controller."))
        if js_error is not None:
            self.log(f"KL25Z joystick open failed: {js_error}")
        if event_error is not None:
            self.log(f"KL25Z event open failed: {event_error}")
        self.js_axes = int(axes or 0)
        self.js_buttons = int(buttons or 0)
        self.js_axis_values = [0] * self.js_axes
        self.js_button_values = [0] * self.js_buttons
        self.event_button_map = {}
        self.input_debug_events_left = 12
        self._build_input_rows()
        axis_values = [f"Axis {idx + 1}" + (" (default Z)" if idx == 2 else "") for idx in range(max(self.js_axes, 1))]
        self.plunger_axis_combo.configure(values=axis_values)
        if self.js_axes > 0:
            self.plunger_axis_combo.current(min(2, self.js_axes - 1))
        status_bits = []
        if self.js_path:
            status_bits.append(self.js_path)
        if self.event_path and self.event_path != self.js_path:
            status_bits.append(self.event_path)
        self.input_status_var.set(f"Running: {' + '.join(status_bits)}")
        self._refresh_input_display()
        self.log(f"KL25Z input test started on {' + '.join(status_bits) if status_bits else '(unknown)'} ({self.js_axes} axes, {self.js_buttons} buttons).")
        self._schedule_poll()

    def _stop_input_test(self):
        if self.input_after_id is not None:
            with contextlib.suppress(Exception):
                self.after_cancel(self.input_after_id)
        self.input_after_id = None
        self._close_input_handles()
        if self.binding_active:
            self._stop_binding_walkthrough(completed=False)
        self.input_status_var.set("Not running")
        self.axis_status_var.set("Axes: (not running)")
        self.plunger_bar.configure(value=0)
        self.plunger_value_label.configure(text="0%")
        self.log("KL25Z input test stopped.")

    def _schedule_poll(self):
        self.input_after_id = self.after(30, self._poll_input_states)

    def _poll_input_states(self):
        changed = False
        prev_button_states = list(self.js_button_values or [])
        fd = self.js_fd
        if fd is not None:
            while True:
                try:
                    data = os.read(fd, 8)
                except BlockingIOError:
                    break
                except Exception as exc:
                    self.log(f"KL25Z joystick read failed: {exc}")
                    self._stop_input_test()
                    return
                if not data or len(data) < 8:
                    break
                _ts, value, ev_type, number = struct.unpack("IhBB", data)
                raw_ev_type = int(ev_type)
                is_init = (raw_ev_type & 0x80) != 0
                ev_type = raw_ev_type & 0x7F
                idx = int(number)
                if is_init:
                    continue
                if ev_type == 0x01 and 0 <= idx < len(self.js_button_values):
                    self.js_button_values[idx] = 1 if int(value) else 0
                    changed = True
                elif ev_type == 0x02 and 0 <= idx < len(self.js_axis_values):
                    self.js_axis_values[idx] = int(value)
                    changed = True
        event_fd = self.event_fd
        if event_fd is not None:
            event_struct = struct.Struct("@llHHi")
            while True:
                try:
                    data = os.read(event_fd, event_struct.size)
                except BlockingIOError:
                    break
                except Exception as exc:
                    self.log(f"KL25Z event read failed: {exc}")
                    self._stop_input_test()
                    return
                if not data or len(data) < event_struct.size:
                    break
                _sec, _usec, ev_type, code, value = event_struct.unpack(data[: event_struct.size])
                if int(ev_type) == 0x01:
                    idx = self.event_button_map.get(int(code))
                    if idx is None:
                        idx = len(self.event_button_map)
                        self.event_button_map[int(code)] = idx
                    if idx >= len(self.js_button_values):
                        self.js_button_values.extend([0] * (idx + 1 - len(self.js_button_values)))
                        self.js_buttons = len(self.js_button_values)
                        self._build_input_rows()
                    self.js_button_values[idx] = 1 if int(value) else 0
                    changed = True
                elif int(ev_type) == 0x03 and 0 <= int(code) < max(8, len(self.js_axis_values)):
                    if int(code) >= len(self.js_axis_values):
                        self.js_axis_values.extend([0] * (int(code) + 1 - len(self.js_axis_values)))
                        self.js_axes = len(self.js_axis_values)
                    self.js_axis_values[int(code)] = int(value)
                    changed = True
        if changed:
            self._refresh_input_display()
            self._capture_binding_press(prev_button_states)
        if self.js_fd is not None or self.event_fd is not None:
            self._schedule_poll()

    def _refresh_input_display(self):
        if self.js_axis_values:
            parts = [f"A{idx + 1}={int(val)}" for idx, val in enumerate(self.js_axis_values[:8])]
            self.axis_status_var.set("Axes: " + ", ".join(parts))
        else:
            self.axis_status_var.set("Axes: (none)")
        for idx, btn in enumerate(self.input_buttons):
            state = 1 if idx < len(self.js_button_values) and self.js_button_values[idx] else 0
            btn.configure(text=f"Button {idx + 1:02d}: {'ON' if state else 'OFF'}")
            if state:
                btn.configure(bg="#14532d", disabledforeground="#dcfce7")
            else:
                btn.configure(bg="#d9d9d9", disabledforeground="#222222")
        axis_idx = self.plunger_axis_combo.current()
        if 0 <= axis_idx < len(self.js_axis_values):
            raw = int(self.js_axis_values[axis_idx])
            if self.plunger_axis_min == self.plunger_axis_max:
                self.plunger_axis_min = raw
                self.plunger_axis_max = raw
            if self.plunger_rest_value is None:
                self.plunger_rest_value = raw
            self.plunger_axis_min = min(int(self.plunger_axis_min), raw)
            self.plunger_axis_max = max(int(self.plunger_axis_max), raw)
            lo = int(self.plunger_axis_min)
            hi = int(self.plunger_axis_max)
            if hi - lo >= 256:
                pct = int(round(((raw - lo) * 100.0) / max(1, hi - lo)))
            else:
                rest = int(self.plunger_rest_value if self.plunger_rest_value is not None else raw)
                delta = abs(raw - rest)
                self.plunger_max_delta = max(int(self.plunger_max_delta), delta)
                pct = 0 if self.plunger_max_delta <= 0 else int(round((delta * 100.0) / max(1, int(self.plunger_max_delta))))
            pct = max(0, min(100, pct))
            self.plunger_bar.configure(value=pct)
            self.plunger_value_label.configure(text=f"{pct}%")

    def _role_to_binding(self, role: str):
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

    def _read_config_var_linux(self, var_id: int, array_index: int = 0):
        hidraw_path = self._open_selected_hidraw()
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

            for _ in range(4):
                with contextlib.suppress(Exception):
                    _read_report(0.02)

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

    def _send_control_report(self, report: bytes):
        payload = bytes(report or b"")
        if len(payload) != 9:
            raise RuntimeError(f"KL25Z control report must be 9 bytes, got {len(payload)}.")
        hidraw_path = self._open_selected_hidraw()
        fd = None
        try:
            fd = os.open(hidraw_path, os.O_RDWR)
            wrote = os.write(fd, payload)
            if wrote != len(payload):
                raise RuntimeError(f"Short hidraw write to {hidraw_path}: wrote {wrote}/{len(payload)} bytes.")
        finally:
            if fd is not None:
                with contextlib.suppress(Exception):
                    os.close(fd)

    def _reports_for_state(self, active_values, total_ports: int):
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

    def _send_port_state(self, port: int, state: int):
        p = max(1, min(128, int(port)))
        level = 255 if int(state) else 0
        reports = self._reports_for_state({p: level}, total_ports=max(p, int(self.port_count_var.get().strip() or "73")))
        for report in reports:
            self._send_control_report(report)

    def _set_input_assignment(self, button_num: int, value: str):
        text = (value or "").strip()
        if text:
            self.input_assignments[int(button_num)] = text
        else:
            self.input_assignments.pop(int(button_num), None)
    def _set_output_assignment(self, port_num: int, value: str):
        text = (value or "").strip()
        if text:
            self.output_assignments[int(port_num)] = text
        else:
            self.output_assignments.pop(int(port_num), None)

    def _advance_binding_prompt(self):
        if self.binding_index >= len(self.binding_roles):
            self._stop_binding_walkthrough(completed=True)
            return
        role = self.binding_roles[self.binding_index]
        self.bind_status_var.set(f"Binding active: press the cabinet button for {role}.")
        self.log(f"KL25Z binding prompt: {role}")

    def _stop_binding_walkthrough(self, completed: bool):
        self.binding_active = False
        self.binding_index = 0
        self.binding_roles = []
        if completed:
            self.bind_status_var.set("Binding complete.")
            self.log("KL25Z binding complete.")
        else:
            self.bind_status_var.set("Binding: off")
            self.log("KL25Z binding stopped.")

    def _capture_binding_press(self, prev_states):
        if not self.binding_active:
            return
        current = list(self.js_button_values or [])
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
        if hit_idx < 0 or self.binding_index >= len(self.binding_roles):
            return
        role = self.binding_roles[self.binding_index]
        button_num = hit_idx + 1
        for existing_button, existing_role in list(self.input_assignments.items()):
            if existing_role == role and int(existing_button) != button_num:
                self.input_assignments.pop(int(existing_button), None)
        self.input_assignments[button_num] = role
        if 0 <= hit_idx < len(self.input_role_vars):
            self.input_role_vars[hit_idx].set(role)
        self.log(f"KL25Z binding: Button {button_num} -> {role}")
        self.binding_index += 1
        if self.binding_index >= len(self.binding_roles):
            self._stop_binding_walkthrough(completed=True)
        else:
            self._advance_binding_prompt()

    def _ensure_output_popup(self):
        if self.output_popup is not None and self.output_popup.winfo_exists():
            return self.output_popup
        dlg = tk.Toplevel(self)
        dlg.title("KL25Z Output Test")
        dlg.geometry("1100x760")
        dlg.transient(self.winfo_toplevel())
        outer = ttk.Frame(dlg, padding=10)
        outer.pack(fill="both", expand=True)
        ttk.Label(
            outer,
            text="Pulse ports and assign output types. Changes are saved with Save input/output assignments on the main tab.",
            justify="left",
        ).pack(anchor="w")
        body = ttk.Frame(outer)
        body.pack(fill="both", expand=True, pady=(10, 0))
        canvas = tk.Canvas(body, highlightthickness=0)
        scroll = ttk.Scrollbar(body, orient="vertical", command=canvas.yview)
        inner = ttk.Frame(canvas)
        inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        popup_window = canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(popup_window, width=max(e.width - 2, 1)))
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        btn_row = ttk.Frame(outer)
        btn_row.pack(fill="x", pady=(10, 0))
        ttk.Button(btn_row, text="Close", command=dlg.withdraw).pack(side="right")
        self.output_popup = dlg
        self.output_popup_canvas = canvas
        self.output_popup_inner = inner
        return dlg

    def _show_output_popup(self):
        dlg = self._ensure_output_popup()
        self._refresh_port_buttons()
        dlg.deiconify()
        dlg.lift()

    def _ensure_input_popup(self):
        if self.input_popup is not None and self.input_popup.winfo_exists():
            return self.input_popup
        dlg = tk.Toplevel(self)
        dlg.title("KL25Z Button Tester")
        dlg.geometry("980x760")
        dlg.transient(self.winfo_toplevel())
        outer = ttk.Frame(dlg, padding=10)
        outer.pack(fill="both", expand=True)
        ttk.Label(
            outer,
            text="Live button states with assignment dropdowns. Start Input Test on the main tab, then use this window for mapping.",
            justify="left",
        ).pack(anchor="w")
        body = ttk.Frame(outer)
        body.pack(fill="both", expand=True, pady=(10, 0))
        canvas = tk.Canvas(body, highlightthickness=0)
        scroll = ttk.Scrollbar(body, orient="vertical", command=canvas.yview)
        inner = ttk.Frame(canvas)
        inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        popup_window = canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(popup_window, width=max(e.width - 2, 1)))
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        btn_row = ttk.Frame(outer)
        btn_row.pack(fill="x", pady=(10, 0))
        ttk.Button(btn_row, text="Close", command=dlg.withdraw).pack(side="right")
        self.input_popup = dlg
        self.input_popup_canvas = canvas
        self.input_popup_inner = inner
        return dlg

    def _show_input_popup(self):
        dlg = self._ensure_input_popup()
        if self.input_after_id is None:
            try:
                self._start_input_test()
            except Exception as exc:
                self.log(f"KL25Z input test failed to start: {exc}")
                messagebox.showwarning("KL25Z Input Test", f"Failed to start KL25Z input test.\n\n{exc}")
                return
        self._build_input_rows()
        dlg.deiconify()
        dlg.lift()


class PicoTab(BaseTab):
    title = "Pico"
    PRODUCT_URL = "https://www.raspberrypi.com/products/raspberry-pi-pico/"
    DOCS_URL = "https://www.raspberrypi.com/documentation/microcontrollers/pico-series.html"
    PINSCAPE_PICO_URL = "https://github.com/mjrgh/PinscapePico/releases"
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
    _usb_core = None
    _usb_util = None
    _pyusb_attempted = False
    _vendor_token = 0x4D500001
    LOCAL_CONFIG_PATH = Path(__file__).resolve().parents[1] / "pico.config"
    PROJECT_ROOT = Path(__file__).resolve().parents[2]
    BUNDLED_FIRMWARES_DIR = _BUNDLE_ROOT / "firmwares"
    BUNDLED_PICO_DIR = BUNDLED_FIRMWARES_DIR / "pico"
    CONFIG_TEMPLATES_DIR = PROJECT_ROOT
    GENERIC_TEMPLATE_PATH = CONFIG_TEMPLATES_DIR / "Starter.json"
    STARTER_TEMPLATE_PATH = GENERIC_TEMPLATE_PATH
    DOWNLOADED_PICO_UF2_PATH = BUNDLED_PICO_DIR / "PinscapePico-pico.uf2"
    BUNDLED_PICO_UF2_NAME = "PinscapePico-pico.uf2"

    def __init__(self, master, app, **kwargs):
        super().__init__(master, app, **kwargs)
        self.device_var = tk.StringVar()
        self.detect_status_var = tk.StringVar(value="Not Detected")
        self.detect_summary_var = tk.StringVar(value="No devices loaded.")
        self.protocol_var = tk.StringVar(value="Pinscape HID (Advanced)")
        self.baud_var = tk.StringVar(value="115200")
        self.port_count_var = tk.StringVar(value="32")
        self.pulse_ms_var = tk.StringVar(value="250")
        self.input_device_var = tk.StringVar()
        self.json_path_var = tk.StringVar()
        self.loaded_json_title_var = tk.StringVar(value="Loaded JSON: (none)")
        self.uf2_path_var = tk.StringVar()
        self.bootsel_path_var = tk.StringVar()
        self.pico_devices = []
        self.port_buttons = []
        self.input_buttons = []
        self.input_states = [0] * 32
        self.input_monitor_running = False
        self.input_monitor_device = ""
        self.input_descs = []
        self.input_rows = []
        self.input_popup = None
        self.input_popup_list = None
        self.input_popup_inner = None
        self.input_popup_rows = []
        self.output_popup = None
        self.output_popup_canvas = None
        self.output_popup_inner = None
        self._popup_flash_after = None
        self._input_monitor_start_after = None
        self.input_prev_states = []
        self.input_baseline_states = []
        self.input_latched_index = -1
        self.input_latch_release_count = 0
        self.input_release_polls_required = 4
        self.input_toggle_source_keys = set()
        self.saved_button_assignments = {}
        self.current_button_assignments = {}
        self.action_options = [
            ("", "(not assigned)"),
            ("start", "Start"),
            ("coin", "Coin"),
            ("rom_menu", "ROM Menu"),
            ("open_door", "Open Door"),
            ("vol_up", "ROM Volume Up"),
            ("vol_down", "ROM Volume Down"),
            ("plunger", "Pull Plunger"),
            ("left_flipper", "Left Flipper"),
            ("right_flipper", "Right Flipper"),
            ("left_magna", "Left Magna Save"),
            ("right_magna", "Right Magna Save"),
            ("quit", "Quit"),
        ]
        self.action_label_to_id = {label: aid for aid, label in self.action_options}
        self.action_id_to_label = {aid: label for aid, label in self.action_options}
        self.input_action_vars = []
        self.plunger_cal_status_var = tk.StringVar(value="Not calibrated")
        self.plunger_help_var = tk.StringVar(
            value="Plunger guidance: click Calibrate Plunger, pull and release twice, then click Apply Calibration."
        )
        self.bind_status_var = tk.StringVar(
            value="Assign actions in the dropdowns next to the detected buttons, then click Send To Pico."
        )
        self.preview_image = None

        hero = ttk.Frame(self)
        hero.pack(fill="x")

        overview = ttk.LabelFrame(hero, text="Pico Overview", padding=12)
        overview.pack(side="left", fill="both", expand=True)
        ttk.Label(
            overview,
            text=(
                "Raspberry Pi Pico boards can run Pinscape Pico firmware for modern HID-based input and output control. "
                "Use this tab to detect the board, test outputs and inputs, and send configuration data."
            ),
            justify="left",
            wraplength=640,
        ).pack(anchor="w")
        overview_actions = ttk.Frame(overview)
        overview_actions.pack(fill="x", pady=(12, 0))
        ttk.Button(overview_actions, text="Open Product Page", command=lambda: self._open_url(self.PRODUCT_URL)).pack(side="left")
        ttk.Button(overview_actions, text="Open Pico Docs", command=lambda: self._open_url(self.DOCS_URL)).pack(
            side="left", padx=(8, 0)
        )
        ttk.Button(overview_actions, text="Pinscape Pico", command=lambda: self._open_url(self.PINSCAPE_PICO_URL)).pack(
            side="left", padx=(8, 0)
        )

        preview_box = ttk.LabelFrame(hero, text="Preview", padding=6)
        preview_box.pack(side="left", anchor="n", padx=(10, 0))
        self.preview_canvas = tk.Canvas(
            preview_box,
            width=280,
            height=170,
            bg="#20252b",
            highlightthickness=1,
            highlightbackground="#4c5562",
        )
        self.preview_canvas.pack()

        top_row = ttk.Frame(self)
        top_row.pack(fill="x", pady=(10, 0))

        detect_box = ttk.LabelFrame(top_row, text="Raspberry Pi Pico USB Detection", padding=8)
        detect_box.pack(side="left", fill="x", expand=True)

        detect_btns = ttk.Frame(detect_box)
        detect_btns.pack(fill="x")
        ttk.Button(detect_btns, text="Detect Pico USB", command=self.detect_device).pack(side="left")
        ttk.Button(detect_btns, text="Create Udev Rule", command=self.create_udev_rule).pack(side="left", padx=(8, 0))
        status_row = ttk.Frame(detect_box)
        status_row.pack(fill="x", pady=(8, 0))
        ttk.Label(status_row, text="Status:").pack(side="left")
        self.detect_status_label = ttk.Label(status_row, textvariable=self.detect_status_var)
        self.detect_status_label.pack(side="left", padx=(8, 0))

        self.device_combo = ttk.Combobox(detect_box, textvariable=self.device_var, state="readonly")
        self.device_combo.pack(fill="x", pady=(8, 4))
        ttk.Label(detect_box, textvariable=self.detect_summary_var, foreground="#5f6b7a").pack(anchor="w")

        self._load_pico_preview()

        output_box = ttk.LabelFrame(self, text="Output Test", padding=8)
        output_box.pack(fill="x", pady=(10, 0))

        controls = ttk.Frame(output_box)
        controls.pack(fill="x")
        ttk.Label(controls, text="Protocol").pack(side="left")
        ttk.Combobox(
            controls,
            textvariable=self.protocol_var,
            state="readonly",
            width=24,
            values=("Pinscape HID (Advanced)",),
        ).pack(side="left", padx=(8, 16))
        ttk.Label(controls, text="Baud").pack(side="left")
        ttk.Spinbox(controls, from_=1200, to=4000000, textvariable=self.baud_var, width=10).pack(side="left", padx=(8, 16))
        ttk.Label(controls, text="Ports").pack(side="left")
        ttk.Spinbox(controls, from_=1, to=128, textvariable=self.port_count_var, width=6, command=self._refresh_port_buttons).pack(
            side="left", padx=(8, 16)
        )
        ttk.Label(controls, text="Pulse (ms)").pack(side="left")
        ttk.Spinbox(controls, from_=20, to=5000, textvariable=self.pulse_ms_var, width=8).pack(side="left", padx=(8, 8))
        ttk.Button(controls, text="Outputs Tester", command=self._show_output_popup).pack(side="left", padx=(8, 0))
        ttk.Label(
            output_box,
            text="Open Outputs Tester to pulse Pico ports in a dedicated window.",
            foreground="#5f6b7a",
            justify="left",
        ).pack(anchor="w", pady=(10, 0))

        input_box = ttk.LabelFrame(self, text="Input Tester", padding=8)
        input_box.pack(fill="x", pady=(10, 0))
        input_row = ttk.Frame(input_box)
        input_row.pack(fill="x")
        ttk.Button(input_row, text="Buttons Tester", command=self._show_input_popup).pack(side="left")
        ttk.Button(input_row, text="BUTTONS", command=self._show_input_summary).pack(side="left", padx=(8, 0))
        ttk.Button(input_row, text="New Config", command=self._new_pico_config).pack(side="left", padx=(8, 0))
        ttk.Button(input_row, text="Load Config", command=self._browse_pico_json).pack(side="left", padx=(8, 0))
        ttk.Button(input_row, text="Flash Config", command=self._send_pico_config).pack(side="left", padx=(8, 0))
        ttk.Button(input_row, text="Flash UF2", command=self._flash_pico_uf2).pack(side="left", padx=(8, 0))
        self.input_status_label = ttk.Label(input_row, text="")
        self.input_status_label.pack(side="left", padx=(8, 0))
        ttk.Label(
            input_box,
            text="Open Buttons Tester to monitor Pico inputs in a dedicated window.",
            wraplength=880,
            foreground="#5f6b7a",
            justify="left",
        ).pack(anchor="w", pady=(8, 0))
        plunger_row = ttk.Frame(input_box)
        plunger_row.pack(fill="x", pady=(8, 0))
        ttk.Label(plunger_row, text="Plunger Pull").pack(side="left")
        self.plunger_bar = ttk.Progressbar(plunger_row, maximum=100, value=0)
        self.plunger_bar.pack(side="left", fill="x", expand=True, padx=(8, 8))
        self.plunger_value_label = ttk.Label(plunger_row, text="0%")
        self.plunger_value_label.pack(side="left")
        plunger_cal_row = ttk.Frame(input_box)
        plunger_cal_row.pack(fill="x", pady=(8, 0))
        ttk.Button(plunger_cal_row, text="Calibrate Plunger", command=self._start_pico_plunger_calibration).pack(
            side="left"
        )
        ttk.Button(plunger_cal_row, text="Apply Calibration", command=self._apply_pico_plunger_calibration).pack(
            side="left", padx=(8, 0)
        )
        ttk.Button(plunger_cal_row, text="Reset Calibration", command=self._reset_pico_plunger_calibration).pack(
            side="left", padx=(8, 0)
        )
        ttk.Label(plunger_cal_row, textvariable=self.plunger_cal_status_var, foreground="#5f6b7a").pack(
            side="left", padx=(12, 0)
        )
        ttk.Label(
            input_box,
            textvariable=self.plunger_help_var,
            wraplength=880,
            foreground="#5f6b7a",
            justify="left",
        ).pack(anchor="w", pady=(8, 0))
        self.input_rows_box = ttk.LabelFrame(input_box, text="Logical Button Map", padding=6)
        self.input_rows_box.pack(fill="both", expand=True, pady=(10, 0))
        self.input_rows_canvas = tk.Canvas(self.input_rows_box, height=220, highlightthickness=0)
        self.input_rows_scroll = ttk.Scrollbar(self.input_rows_box, orient="vertical", command=self.input_rows_canvas.yview)
        self.input_rows_inner = ttk.Frame(self.input_rows_canvas)
        self.input_rows_inner.bind(
            "<Configure>",
            lambda _e: self.input_rows_canvas.configure(scrollregion=self.input_rows_canvas.bbox("all")),
        )
        self.input_rows_window = self.input_rows_canvas.create_window((0, 0), window=self.input_rows_inner, anchor="nw")
        self.input_rows_canvas.bind(
            "<Configure>",
            lambda e: self.input_rows_canvas.itemconfigure(self.input_rows_window, width=max(e.width - 2, 1)),
        )
        self.input_rows_canvas.configure(yscrollcommand=self.input_rows_scroll.set)
        self.input_rows_canvas.pack(side="left", fill="both", expand=True)
        self.input_rows_scroll.pack(side="right", fill="y")
        bind_box = ttk.LabelFrame(input_box, text="Interactive Button Config", padding=6)
        bind_box.pack(fill="both", expand=True, pady=(10, 0))
        bind_top = ttk.Frame(bind_box)
        bind_top.pack(fill="x")
        ttk.Button(bind_top, text="Load Config", command=self._browse_pico_json).pack(side="left")
        ttk.Button(bind_top, text="Load Defaults", command=self._load_pico_interactive_defaults).pack(side="left")
        ttk.Button(bind_top, text="Load Config", command=self._browse_pico_json).pack(side="left", padx=(8, 0))
        ttk.Button(bind_top, text="Save Config", command=self._save_local_pico_button_config).pack(side="left", padx=(8, 0))
        ttk.Button(bind_top, text="Send To Pico", command=self._confirm_send_pico_config).pack(side="left", padx=(8, 0))
        ttk.Button(bind_top, text="Flash Config", command=self._send_pico_config).pack(side="left", padx=(8, 0))
        ttk.Label(
            bind_box,
            textvariable=self.bind_status_var,
            wraplength=880,
            foreground="#5f6b7a",
            justify="left",
        ).pack(anchor="w", pady=(8, 0))
        self.bind_rows_box = tk.Text(bind_box, height=6, wrap="word")
        self.bind_rows_box.pack(fill="both", expand=True, pady=(6, 0))
        self.bind_rows_box.insert(
            "1.0",
            "Use the dropdown next to each detected Pico button to choose an action.\n"
            "Then click Send To Pico to merge those mappings into the current Pico config and write it back.\n",
        )
        self.bind_rows_box.configure(state="disabled")

        cfg_box = ttk.LabelFrame(self, text="Config Upload", padding=8)
        cfg_box.pack(fill="both", expand=True, pady=(10, 0))
        cfg_row = ttk.Frame(cfg_box)
        cfg_row.pack(fill="x")
        ttk.Entry(cfg_row, textvariable=self.json_path_var).pack(side="left", fill="x", expand=True)
        ttk.Button(cfg_row, text="New Config", command=self._new_pico_config).pack(side="left", padx=(8, 0))
        ttk.Button(cfg_row, text="Load Config", command=self._browse_pico_json).pack(side="left", padx=(8, 0))
        ttk.Button(cfg_row, text="Flash Config", command=self._send_pico_config).pack(side="left", padx=(8, 0))
        ttk.Button(cfg_row, text="Browse", command=self._browse_pico_json).pack(side="left", padx=(8, 0))
        ttk.Button(cfg_row, text="Save Current Config", command=self._save_current_pico_config).pack(side="left", padx=(8, 0))
        ttk.Button(cfg_row, text="Show Config", command=self._show_pico_json).pack(side="left", padx=(8, 0))
        ttk.Button(cfg_row, text="Read Device JSON", command=self._read_pico_device_json).pack(side="left", padx=(8, 0))
        ttk.Button(cfg_row, text="Send Config", command=self._send_pico_config).pack(side="left", padx=(8, 0))
        ttk.Button(cfg_row, text="Clear Log", command=self._clear_pico_log).pack(side="left", padx=(8, 0))
        ttk.Label(cfg_box, textvariable=self.loaded_json_title_var, foreground="#087ea4").pack(anchor="w", pady=(8, 6))
        self.pico_log = tk.Text(cfg_box, height=8, wrap="word")
        self.pico_log.pack(fill="both", expand=True)

        uf2_box = ttk.LabelFrame(self, text="Firmware (UF2)", padding=8)
        uf2_box.pack(fill="x", pady=(10, 0))
        uf2_row = ttk.Frame(uf2_box)
        uf2_row.pack(fill="x")
        ttk.Entry(uf2_row, textvariable=self.uf2_path_var).pack(side="left", fill="x", expand=True)
        ttk.Button(uf2_row, text="Browse UF2", command=self._browse_pico_uf2).pack(side="left", padx=(8, 0))
        bootsel_row = ttk.Frame(uf2_box)
        bootsel_row.pack(fill="x", pady=(8, 0))
        ttk.Entry(bootsel_row, textvariable=self.bootsel_path_var).pack(side="left", fill="x", expand=True)
        ttk.Button(bootsel_row, text="Detect BOOTSEL", command=self._detect_pico_bootsel_drive).pack(side="left", padx=(8, 0))
        ttk.Button(bootsel_row, text="Browse Drive", command=self._browse_pico_bootsel_drive).pack(side="left", padx=(8, 0))
        uf2_actions = ttk.Frame(uf2_box)
        uf2_actions.pack(fill="x", pady=(8, 0))
        ttk.Button(uf2_actions, text="Read Firmware Info", command=self._read_pico_firmware_info).pack(side="left")
        ttk.Button(uf2_actions, text="Flash UF2", command=self._flash_pico_uf2).pack(side="left", padx=(8, 0))
        ttk.Label(
            uf2_box,
            text="Hold BOOTSEL while plugging in the Pico, then copy the UF2 to the RPI-RP2 drive.",
            wraplength=880,
            foreground="#5f6b7a",
            justify="left",
        ).pack(anchor="w", pady=(8, 0))

        info = ttk.LabelFrame(self, text="Pico Info", padding=8)
        info.pack(fill="both", expand=True, pady=(10, 0))
        self.info = tk.Text(info, height=10, wrap="word")
        self.info.pack(fill="both", expand=True)

        guessed_uf2 = self._guess_latest_pico_uf2()
        if guessed_uf2:
            self.uf2_path_var.set(guessed_uf2)
        self._load_local_pico_button_config()
        self._set_detect_status(False)

    def _append_pico_log(self, message: str):
        self.pico_log.insert("end", str(message) + "\n")
        self.pico_log.see("end")
        self.log(message)

    def _clear_pico_log(self):
        self.pico_log.delete("1.0", "end")
        self.log("Pico log cleared.")

    def _set_detect_status(self, detected: bool, detail: str = ""):
        label = f"Detected: {detail}" if detected and detail else "Detected" if detected else "Not Detected"
        color = "#0a7a0a" if detected else "#a00000"
        self.detect_status_var.set(label)
        self.detect_status_label.configure(foreground=color)

    def _load_pico_preview(self):
        candidates = [asset_path("pico.png"), asset_path("pico-2.png"), asset_path("pico.jpg")]
        c = self.preview_canvas
        c.delete("all")
        for image_path in candidates:
            if not image_path.exists():
                continue
            try:
                image = tk.PhotoImage(file=str(image_path))
                width = max(image.width(), 1)
                height = max(image.height(), 1)
                scale = max((width + 279) // 280, (height + 159) // 160, 1)
                if scale > 1:
                    image = image.subsample(scale, scale)
                self.preview_image = image
                c.create_image(140, 85, image=image)
                return
            except Exception:
                continue
        c.create_text(140, 85, text="Pico preview", fill="#f0f3f7", font=("TkDefaultFont", 12, "bold"))

    def _selected_pico_device(self):
        idx = self.device_combo.current()
        if 0 <= idx < len(self.pico_devices):
            return self.pico_devices[idx]
        label = self.device_var.get().strip()
        for dev in self.pico_devices:
            if self._pico_device_label(dev) == label:
                return dev
        return self.pico_devices[0] if self.pico_devices else None

    def _selected_serial_port(self):
        dev = self._selected_pico_device()
        if dev:
            port = str(dev.get("serial_port", "") or "").strip()
            if port:
                return port
        candidates = []
        for pd in collect_serial_port_details():
            device = str(pd.get("device", "") or "").strip()
            desc = f"{device} {pd.get('description', '')} {pd.get('manufacturer', '')}".lower()
            if any(token in desc for token in ("pinscape", "pico", "rp2040")):
                candidates.append(device)
        if candidates:
            return best_serial_port(candidates)
        ports = serial_ports()
        return best_serial_port(ports)

    def _pico_device_label(self, dev):
        name = str(dev.get("name", "") or "Pico").strip()
        serial_port = str(dev.get("serial_port", "") or "").strip()
        vendor = str(dev.get("vendor", "") or "").strip()
        product = str(dev.get("product", "") or "").strip()
        vidpid = ""
        if vendor and product:
            vidpid = f" [{vendor}:{product}]"
        if serial_port:
            return f"{name}{vidpid} | {serial_port}"
        return f"{name}{vidpid}"

    def refresh(self):
        current = self.device_var.get().strip()
        devices = collect_pico_usb_devices()
        port_details = collect_serial_port_details()
        enriched = []
        seen = set()
        for dev in devices:
            item = dict(dev)
            port = match_serial_port_for_device(dev, port_details)
            if port:
                item["serial_port"] = port
            key = (item.get("path", ""), item.get("serial_port", ""), item.get("vendor", ""), item.get("product", ""))
            if key in seen:
                continue
            seen.add(key)
            enriched.append(item)

        for pd in port_details:
            device = str(pd.get("device", "") or "").strip()
            desc = f"{device} {pd.get('description', '')} {pd.get('manufacturer', '')}".lower()
            if not any(token in desc for token in ("pico", "pinscape", "rp2040", "usbmodem")):
                continue
            item = {
                "name": pd.get("description") or pd.get("device") or "Pico Serial",
                "vendor": f"0x{int(pd.get('vid') or 0):04x}" if pd.get("vid") is not None else "",
                "product": f"0x{int(pd.get('pid') or 0):04x}" if pd.get("pid") is not None else "",
                "serial": pd.get("serial", "") or "",
                "manufacturer": pd.get("manufacturer", "") or "",
                "path": pd.get("device", "") or "",
                "serial_port": pd.get("device", "") or "",
            }
            key = (item.get("path", ""), item.get("serial_port", ""), item.get("vendor", ""), item.get("product", ""))
            if key in seen:
                continue
            seen.add(key)
            enriched.append(item)

        self.pico_devices = enriched
        labels = [self._pico_device_label(dev) for dev in enriched]
        self.device_combo["values"] = labels
        if current and current in labels:
            self.device_var.set(current)
        elif labels:
            self.device_var.set(labels[0])
            self.device_combo.current(0)
        else:
            self.device_var.set("")
        self.detect_summary_var.set(f"Detected {len(enriched)} device(s)." if enriched else "No Pico/RP2040 USB devices found.")
        self._set_detect_status(bool(enriched), str(len(enriched)) + " device(s)" if enriched else "")
        self.read_info()

    def detect_device(self):
        self.refresh()
        dev = self._selected_pico_device()
        if dev:
            port = str(dev.get("serial_port", "") or "").strip()
            self._set_detect_status(True, port or self._pico_device_label(dev))
            self.log(f"Pico detect: {self._pico_device_label(dev)}")
        else:
            self.log("Pico detect: no matching device found.")

    def read_info(self):
        dev = self._selected_pico_device()
        lines = ["=== Pico Device Info ==="]
        if dev:
            lines.extend(
                [
                    f"Selected Device: {self._pico_device_label(dev)}",
                    f"USB Path: {dev.get('path', '(unknown)')}",
                    f"Vendor/Product: {dev.get('vendor', '(unknown)')} / {dev.get('product', '(unknown)')}",
                    f"Serial: {dev.get('serial', '(unknown)')}",
                    f"Manufacturer: {dev.get('manufacturer', '(unknown)')}",
                    f"Serial Port: {dev.get('serial_port', '(none)')}",
                ]
            )
        else:
            lines.append("Selected Device: (none)")
        lines.extend(
            [
                "",
                f"Detected Pico Devices: {len(self.pico_devices)}",
            ]
        )
        lines.extend(f"- {self._pico_device_label(item)}" for item in self.pico_devices)
        lines.extend(
            [
                "",
                "hidraw devices:",
                *(["(none)"] if not hidraw_devices() else hidraw_devices()),
                "",
                "serial ports:",
                *(["(none)"] if not serial_ports() else serial_ports()),
            ]
        )
        self.info.delete("1.0", "end")
        self.info.insert("1.0", "\n".join(lines))
        self.log("Read Pico Info completed in Tk app.")

    def _refresh_port_buttons(self):
        if self.output_popup_inner is None:
            return
        for child in self.output_popup_inner.winfo_children():
            child.destroy()
        self.port_buttons = []
        try:
            count = max(1, min(128, int(str(self.port_count_var.get()).strip() or "32")))
        except Exception:
            count = 32
            self.port_count_var.set("32")
        for index in range(count):
            port = index + 1
            button = tk.Button(
                self.output_popup_inner,
                text=f"Port {port}",
                width=10,
                command=lambda n=port: self._pulse_pico_port(n),
            )
            row = index // 8
            col = index % 8
            button.grid(row=row, column=col, padx=3, pady=3, sticky="ew")
            self.port_buttons.append(button)
        for col in range(8):
            self.output_popup_inner.grid_columnconfigure(col, weight=1)

    def _ensure_output_popup(self):
        if self.output_popup is not None and self.output_popup.winfo_exists():
            return self.output_popup
        dlg = tk.Toplevel(self)
        dlg.title("Pico Outputs Tester")
        dlg.geometry("980x760")
        dlg.transient(self.winfo_toplevel())
        outer = ttk.Frame(dlg, padding=10)
        outer.pack(fill="both", expand=True)
        ttk.Label(
            outer,
            text="Pulse Pico output ports in a dedicated window. Port count and pulse time use the main tab settings.",
            justify="left",
        ).pack(anchor="w")
        body = ttk.Frame(outer)
        body.pack(fill="both", expand=True, pady=(10, 0))
        canvas = tk.Canvas(body, highlightthickness=0)
        scroll = ttk.Scrollbar(body, orient="vertical", command=canvas.yview)
        inner = ttk.Frame(canvas)
        inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        popup_window = canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(popup_window, width=max(e.width - 2, 1)))
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        btn_row = ttk.Frame(outer)
        btn_row.pack(fill="x", pady=(10, 0))
        ttk.Button(btn_row, text="All Off", command=self._all_outputs_off).pack(side="left")
        ttk.Button(btn_row, text="Close", command=dlg.withdraw).pack(side="right")
        self.output_popup = dlg
        self.output_popup_canvas = canvas
        self.output_popup_inner = inner
        return dlg

    def _show_output_popup(self):
        dlg = self._ensure_output_popup()
        self._refresh_port_buttons()
        dlg.deiconify()
        dlg.lift()

    def _send_pico_port_state(self, port: int, state: int):
        selected = self._selected_pico_device()
        if self._ensure_pyusb_loaded() and selected:
            vendor = str(selected.get("vendor", "") or "").strip()
            product = str(selected.get("product", "") or "").strip()
            if vendor and product:
                with contextlib.suppress(Exception):
                    self._vendor_set_output_test_mode(False, timeout_ms=0)
                    used_idx = self._vendor_set_logical_output_port(port, 255 if int(state) else 0)
                    return f"Pinscape Vendor port {used_idx}"

        if serial is None:
            raise RuntimeError("pyserial is missing in this runtime.")
        serial_port = self._selected_serial_port()
        if not serial_port:
            raise RuntimeError("No Pico serial port selected.")
        baud = max(1200, int(str(self.baud_var.get()).strip() or "115200"))
        payload = f"P{int(port)}={1 if int(state) else 0}\n".encode("utf-8", errors="ignore")
        with serial.Serial(port=serial_port, baudrate=baud, timeout=0.2, write_timeout=0.5) as ser_obj:
            ser_obj.write(payload)
            ser_obj.flush()
        return serial_port

    def _pulse_pico_port(self, port: int):
        try:
            pulse_ms = max(20, int(str(self.pulse_ms_var.get()).strip() or "250"))
        except Exception:
            pulse_ms = 250
        button = self.port_buttons[port - 1]

        def task():
            original_bg = button.cget("bg")
            original_fg = button.cget("fg")
            try:
                button.configure(bg="#1f7a1f", fg="white", activebackground="#2b9b2b")
                used_port = self._send_pico_port_state(port, 1)
                self._append_pico_log(f"Pico test: port {port} ON via {used_port}")
                time.sleep(pulse_ms / 1000.0)
                used_port = self._send_pico_port_state(port, 0)
                self._append_pico_log(f"Pico test: port {port} OFF via {used_port}")
            finally:
                button.configure(bg=original_bg, fg=original_fg, activebackground=original_bg)

        self.app.run_async(task, on_error_message=f"Pico port {port} test failed")

    def _all_outputs_off(self):
        def task():
            try:
                for port in range(1, len(self.port_buttons) + 1):
                    self._send_pico_port_state(port, 0)
                    time.sleep(0.005)
                self._append_pico_log(f"Pico: all {len(self.port_buttons)} outputs set OFF.")
            except Exception as exc:
                raise RuntimeError(str(exc))

        self.app.run_async(task, on_error_message="Pico all-off failed")

    def _show_text_dialog(self, title: str, text: str):
        dlg = tk.Toplevel(self)
        dlg.title(title)
        dlg.geometry("920x700")
        dlg.transient(self.winfo_toplevel())
        layout = ttk.Frame(dlg, padding=10)
        layout.pack(fill="both", expand=True)
        box = tk.Text(layout, wrap="word")
        box.insert("1.0", text)
        box.configure(state="disabled")
        box.pack(fill="both", expand=True)
        btns = ttk.Frame(layout)
        btns.pack(fill="x", pady=(10, 0))
        ttk.Button(btns, text="Copy", command=lambda: self._copy_to_clipboard(text)).pack(side="left")
        ttk.Button(btns, text="Close", command=dlg.destroy).pack(side="right")

    def _browse_pico_json(self):
        current = self.json_path_var.get().strip()
        initialdir = ""
        initialfile = ""
        if current:
            current_path = Path(current)
            initialdir = str(current_path.parent)
            initialfile = current_path.name
        elif self.CONFIG_TEMPLATES_DIR.exists():
            initialdir = str(self.CONFIG_TEMPLATES_DIR)
        path = filedialog.askopenfilename(
            title="Select Pico Config JSON",
            initialdir=initialdir or None,
            initialfile=initialfile or None,
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
        )
        if path:
            self.json_path_var.set(path)
            self.loaded_json_title_var.set(f"Loaded JSON: {Path(path).name}")
            try:
                raw = Path(path).read_text(encoding="utf-8")
                self._load_button_assignments_from_text(raw)
                if self.input_descs:
                    self._build_input_rows()
                else:
                    self._refresh_input_popup_items()
                self._append_pico_log(f"Reloaded Pico button assignments from selected JSON: {path}")
            except Exception as exc:
                self._append_pico_log(f"Pico JSON selected but button assignments were not reloaded: {exc}")

    def _new_pico_config(self):
        template = self.GENERIC_TEMPLATE_PATH if self.GENERIC_TEMPLATE_PATH.exists() else self.STARTER_TEMPLATE_PATH
        if not template.exists():
            messagebox.showwarning(
                "New Pico Config",
                f"Generic Pico template not found:\n\n{template}",
            )
            return
        dest = filedialog.asksaveasfilename(
            title="Create New Pico Config",
            initialdir=str(self.CONFIG_TEMPLATES_DIR) if self.CONFIG_TEMPLATES_DIR.exists() else None,
            defaultextension=".json",
            initialfile="PinscapePico-Generic.json",
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
        )
        if not dest:
            return
        try:
            Path(dest).write_text(template.read_text(encoding="utf-8"), encoding="utf-8")
        except Exception as exc:
            messagebox.showwarning("New Pico Config", f"Could not create new config.\n\n{exc}")
            return
        self.json_path_var.set(dest)
        self.loaded_json_title_var.set(f"Loaded JSON: {Path(dest).name}")
        try:
            self._load_button_assignments_from_text(template.read_text(encoding="utf-8"))
            if self.input_descs:
                self._build_input_rows()
            else:
                self._refresh_input_popup_items()
        except Exception as exc:
            self._append_pico_log(f"New Pico config created but button assignments were not refreshed: {exc}")
        self._append_pico_log(f"Created new Pico config from generic template {template.name}: {dest}")

    def _show_pico_json(self):
        path = self.json_path_var.get().strip()
        if not path:
            messagebox.showinfo("Show Pico Config", "Select a Pico config JSON file first.")
            return
        try:
            raw = Path(path).read_text(encoding="utf-8")
            try:
                text = json.dumps(json.loads(raw), indent=2)
            except Exception:
                text = raw
            self._show_text_dialog(f"Pico JSON: {Path(path).name}", text)
            self._append_pico_log(f"Pico JSON loaded: {path}")
        except Exception as exc:
            messagebox.showwarning("Show Pico Config", f"Could not load JSON.\n\n{exc}")

    def _save_current_pico_config(self):
        path = self.json_path_var.get().strip()
        if not path:
            messagebox.showinfo("Save Current Config", "Load or generate a Pico config first.")
            return
        src = Path(path)
        if not src.exists():
            messagebox.showinfo("Save Current Config", "Current Pico config file was not found on disk.")
            return
        dest = filedialog.asksaveasfilename(
            title="Save Current Pico Config",
            initialdir=str(src.parent) if src.parent.exists() else (str(self.CONFIG_TEMPLATES_DIR) if self.CONFIG_TEMPLATES_DIR.exists() else None),
            defaultextension=".json",
            initialfile=src.name if src.name else "pico.config.json",
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
        )
        if not dest:
            return
        try:
            Path(dest).write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
        except Exception as exc:
            messagebox.showwarning("Save Current Config", f"Could not save current config.\n\n{exc}")
            return
        self._append_pico_log(f"Saved current Pico config: {dest}")
        messagebox.showinfo("Save Current Config", f"Saved current Pico config to:\n\n{dest}")

    def _extract_first_json_block(self, text: str):
        start = str(text or "").find("{")
        if start < 0:
            return ""
        depth = 0
        for idx in range(start, len(text)):
            ch = text[idx]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return text[start : idx + 1]
        return ""

    def _normalize_pico_key_name(self, key: str):
        return re.sub(r"\s+", " ", (key or "").strip().lower())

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

    def _read_pico_device_json(self):
        if serial is None:
            messagebox.showwarning("Read Device JSON", "pyserial is missing in this runtime.")
            return
        serial_port = self._selected_serial_port()
        if not serial_port:
            messagebox.showinfo("Read Device JSON", "Detect and select a Pico device first.")
            return

        def task():
            baud = max(1200, int(str(self.baud_var.get()).strip() or "115200"))
            probe_cmds = ("GET_CONFIG_JSON\n", "GET_JSON\n", "GET_CONFIG\n", "CONFIG?\n", "DUMP_JSON\n")
            transcript = []
            result = ""
            with serial.Serial(port=serial_port, baudrate=baud, timeout=0.25, write_timeout=0.5) as ser_obj:
                try:
                    ser_obj.reset_input_buffer()
                    ser_obj.reset_output_buffer()
                except Exception:
                    pass
                for cmd in probe_cmds:
                    ser_obj.write(cmd.encode("utf-8", errors="ignore"))
                    ser_obj.flush()
                    time.sleep(0.15)
                    chunk = ser_obj.read(4096).decode("utf-8", errors="ignore")
                    if chunk:
                        transcript.append(chunk)
                        maybe = self._extract_first_json_block(chunk)
                        if maybe:
                            result = maybe
                            break
                if not result:
                    full = "".join(transcript)
                    result = self._extract_first_json_block(full)
            if not result:
                raise RuntimeError("Device did not return readable JSON over serial.")
            self._append_pico_log(f"Read JSON from serial:{serial_port}")
            self._show_text_dialog(f"Pico Device JSON ({serial_port})", json.dumps(json.loads(result), indent=2))

        self.app.run_async(task, on_error_message="Read Pico device JSON failed")

    def _send_pico_config(self):
        path = self.json_path_var.get().strip()
        if not path:
            messagebox.showinfo("Send Pico Config", "Select a Pico config file first.")
            return

        def task():
            raw = Path(path).read_text(encoding="utf-8")
            self._append_pico_log(f"=== Pico Config Send ===")
            self._append_pico_log(f"Config file: {path}")
            try:
                self._vendor_put_config(raw, file_id=0x00)
                self._append_pico_log("Pico config send complete (Vendor).")
                with contextlib.suppress(Exception):
                    self._vendor_reset_normal()
                    self._append_pico_log("Pico reset command sent to apply new config.")
                with contextlib.suppress(Exception):
                    time.sleep(0.8)
                    verify_txt = self._vendor_get_config(file_id=0x00)
                    if verify_txt:
                        self._append_pico_log("Pico config read-back succeeded after flash.")
                time.sleep(0.8)
                self.after(0, self.detect_device)
                self.after(
                    0,
                    lambda: messagebox.showinfo("Flash Config", "Pinscape Pico flashed successfully!"),
                )
                return
            except Exception as vendor_exc:
                self._append_pico_log(f"Pico vendor config send failed, falling back to serial: {vendor_exc}")

            serial_port = self._selected_serial_port()
            if not serial_port:
                raise RuntimeError("Detect and select a Pico serial device first.")
            baud = max(1200, int(str(self.baud_var.get()).strip() or "115200"))
            with serial.Serial(port=serial_port, baudrate=baud, timeout=0.25, write_timeout=0.5) as ser_obj:
                payload = raw if raw.endswith("\n") else raw + "\n"
                ser_obj.write(payload.encode("utf-8", errors="ignore"))
                ser_obj.flush()
                time.sleep(0.25)
                rsp = ser_obj.read(4096).decode("utf-8", errors="ignore").strip()
            self._append_pico_log(f"Pico config payload sent over serial: {serial_port}")
            if rsp:
                self._append_pico_log(f"Device response: {rsp}")
            time.sleep(0.8)
            self.after(0, self.detect_device)
            self.after(
                0,
                lambda: messagebox.showinfo("Flash Config", "Pinscape Pico flashed successfully!"),
            )

        self.app.run_async(task, on_error_message="Pico config send failed")

    def _guess_latest_pico_uf2(self):
        candidates = []
        if self.DOWNLOADED_PICO_UF2_PATH.exists():
            return str(self.DOWNLOADED_PICO_UF2_PATH)
        bundled = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2])) / "firmwares" / "pico" / self.BUNDLED_PICO_UF2_NAME
        if bundled.exists():
            return str(bundled)
        for base in (
            self.PINSCAPE_PICO_RELEASE_DIR,
            Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2])) / "firmwares",
            Path.home() / "Downloads",
        ):
            if not base.exists():
                continue
            for path in base.rglob("*.uf2"):
                low = path.name.lower()
                if "pico" in low or "pinscape" in low or "rp2040" in low:
                    candidates.append(path)
        if not candidates:
            return ""
        candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        return str(candidates[0])

    def _browse_pico_uf2(self):
        current = self.uf2_path_var.get().strip() or self._guess_latest_pico_uf2()
        initialdir = ""
        initialfile = ""
        if current:
            cur_path = Path(current)
            initialdir = str(cur_path.parent)
            initialfile = cur_path.name
        path = filedialog.askopenfilename(
            title="Select Pico UF2 Firmware",
            initialdir=initialdir or None,
            initialfile=initialfile or None,
            filetypes=[("UF2 files", "*.uf2"), ("All files", "*.*")],
        )
        if path:
            self.uf2_path_var.set(path)

    def _find_pico_bootsel_mounts(self):
        mounts = []
        for base in (Path("/media"), Path("/run/media"), Path("/mnt"), Path.home() / "media"):
            if not base.exists():
                continue
            for path in base.rglob("*"):
                if not path.is_dir():
                    continue
                low = path.name.lower()
                if low in ("rpi-rp2", "picoboot", "rp2040", "pico"):
                    mounts.append(str(path))
        return sorted(set(mounts))

    def _detect_pico_bootsel_drive(self):
        mounts = self._find_pico_bootsel_mounts()
        if not mounts:
            messagebox.showinfo(
                "Detect BOOTSEL",
                "No BOOTSEL drive found.\n\nHold BOOTSEL while plugging in the Pico, then try again.",
            )
            return
        self.bootsel_path_var.set(mounts[0])
        self._append_pico_log(f"Pico BOOTSEL detected: {mounts[0]}")

    def _browse_pico_bootsel_drive(self):
        path = filedialog.askdirectory(title="Select Pico BOOTSEL Drive")
        if path:
            self.bootsel_path_var.set(path)

    def _read_pico_firmware_info(self):
        dev = self._selected_pico_device()
        text = [
            "=== Pico Firmware Info ===",
            f"Selected Device: {self._pico_device_label(dev) if dev else '(none)'}",
            f"Selected UF2: {self.uf2_path_var.get().strip() or '(none)'}",
            f"BOOTSEL Path: {self.bootsel_path_var.get().strip() or '(none)'}",
            "",
            "Notes:",
            "- Pinscape Pico does not always expose a human-readable firmware version over USB.",
            "- Use Read Device JSON for config-side inspection when supported.",
            "- Use BOOTSEL + UF2 for firmware replacement.",
        ]
        self._show_text_dialog("Pico Firmware Info", "\n".join(text))
        self._append_pico_log("Read Pico Firmware Info completed in Tk app.")

    def _flash_pico_uf2(self):
        current = self.uf2_path_var.get().strip() or self._guess_latest_pico_uf2()
        if current:
            self.uf2_path_var.set(current)
        self._browse_pico_uf2()
        uf2_path = self.uf2_path_var.get().strip()
        target = self.bootsel_path_var.get().strip()
        if not uf2_path:
            messagebox.showinfo("Flash UF2", "Select a Pico UF2 file first.")
            return
        if not target:
            mounts = self._find_pico_bootsel_mounts()
            if mounts:
                target = mounts[0]
                self.bootsel_path_var.set(target)
        if not target:
            messagebox.showinfo(
                "Flash UF2",
                "BOOTSEL drive not found.\n\nHold BOOTSEL while plugging in the Pico, then try again.",
            )
            return

        def task():
            try:
                src = Path(uf2_path)
                dst = Path(target) / src.name
                shutil.copy2(src, dst)
                self._append_pico_log(f"=== Pico UF2 Flash ===")
                self._append_pico_log(f"Copied {src} -> {dst}")
                self.after(
                    0,
                    lambda: messagebox.showinfo(
                        "Flash UF2",
                        f"Pinscape Pico UF2 flashed successfully.\n\nSource:\n{src}\n\nTarget:\n{dst}",
                    ),
                )
            except Exception as exc:
                self.after(0, lambda: messagebox.showwarning("Flash UF2", f"Pinscape Pico UF2 flash failed.\n\n{exc}"))
                raise

        self.app.run_async(task, on_error_message="Pico UF2 flash failed")

    def _show_input_summary(self):
        if self.input_monitor_running:
            self._stop_input_monitor()
            return
        self.input_status_label.configure(text="Starting...")
        self.plunger_bar.configure(value=0)
        self.plunger_value_label.configure(text="0%")
        self.read_info()
        self._show_input_popup()
        self._clear_input_rows()
        self.input_descs = []
        self.current_button_assignments = {}
        self._refresh_input_popup_items()
        self._set_input_monitor_status("Waiting for Pico USB...")
        self._start_input_monitor()
        self._append_pico_log("Pico input monitor started.")

    def _start_pico_plunger_calibration(self):
        self.plunger_cal_status_var.set("Calibrating")
        self.plunger_help_var.set("Pull and release the plunger twice, then click Apply Calibration.")
        self._append_pico_log("Pico plunger calibration started.")

    def _apply_pico_plunger_calibration(self):
        self.plunger_cal_status_var.set("CALIBRATED")
        self.plunger_help_var.set(
            "CALIBRATED. If needed, click Send To Pico to store the calibration on the device."
        )
        self._append_pico_log("Pico plunger calibration applied in Tk.")

    def _reset_pico_plunger_calibration(self):
        self.plunger_cal_status_var.set("Not calibrated")
        self.plunger_help_var.set(
            "Plunger guidance: click Calibrate Plunger, pull and release twice, then click Apply Calibration."
        )
        self._append_pico_log("Pico plunger calibration reset.")

    def _send_pico_plunger_calibration_to_device(self):
        self._append_pico_log("Pico plunger Send To Pico is not fully ported in Tk yet.")
        messagebox.showinfo(
            "Pico Plunger Calibration",
            "Send To Pico is not fully ported in the Tk app yet.\n\nUse the Qt app for device-side plunger calibration writes for now.",
        )

    def _open_pico_button_config_wizard(self):
        self._append_pico_log("Pico Button Config Wizard is not fully ported in Tk yet.")
        messagebox.showinfo(
            "Pico Button Config Wizard",
            "The full Button Config Wizard is not fully ported in the Tk app yet.\n\nThe live tester and logical button map are available here.",
        )

    def _load_pico_interactive_defaults(self):
        self.bind_status_var.set("Defaults loaded. Capture/apply wiring is still being ported in Tk.")
        self.bind_rows_box.configure(state="normal")
        self.bind_rows_box.delete("1.0", "end")
        defaults = [
            "Start -> 1",
            "Coin -> 5",
            "ROM Menu -> 7",
            "Open Door -> home",
            "ROM Volume Up -> 8",
            "ROM Volume Down -> 9",
            "Pull Plunger -> enter",
            "Left Flipper -> left shift",
            "Right Flipper -> right shift",
            "Left Magna Save -> left ctrl / left command",
            "Right Magna Save -> right ctrl / right command",
            "Quit -> escape",
        ]
        self.bind_rows_box.insert("1.0", "\n".join(defaults) + "\n")
        self.bind_rows_box.configure(state="disabled")
        labels = [
            "Start",
            "Coin",
            "ROM Menu",
            "Open Door",
            "ROM Volume Up",
            "ROM Volume Down",
            "Pull Plunger",
            "Left Flipper",
            "Right Flipper",
            "Left Magna Save",
            "Right Magna Save",
            "Quit",
        ]
        for idx, var in enumerate(self.input_action_vars):
            var.set(labels[idx] if idx < len(labels) else "(not assigned)")
        self._append_pico_log("Pico interactive defaults loaded.")

    def _start_pico_interactive_capture(self):
        self.bind_status_var.set("Capture is not fully ported in Tk yet.")
        self._append_pico_log("Pico interactive capture start requested.")

    def _stop_pico_interactive_capture(self):
        self.bind_status_var.set("Capture stopped.")
        self._append_pico_log("Pico interactive capture stopped.")

    def _apply_pico_interactive_bindings_to_json(self):
        self.bind_status_var.set("Apply To JSON is not fully ported in Tk yet.")
        self._append_pico_log("Pico Apply To JSON requested.")

    def _apply_and_send_pico_interactive_bindings(self):
        self.bind_status_var.set("Apply + Send Config is not fully ported in Tk yet.")
        self._append_pico_log("Pico Apply + Send Config requested.")

    def _confirm_send_pico_config(self):
        ok = messagebox.askyesno(
            "Send To Pico",
            "Read the current config from the Pico, merge the selected button mappings, and send it back?",
        )
        if not ok:
            return
        self._merge_button_mappings_and_send()

    def _merge_button_mappings_and_send(self):
        if not self.input_descs:
            messagebox.showinfo("Send To Pico", "Load Pico button mappings first with BUTTONS.")
            return

        def task():
            txt, source_kind, _name = self._fetch_current_pico_config_text()
            raw = txt or ""
            extracted = self._extract_first_json_block(raw) or raw
            data = json.loads(extracted)
            if not isinstance(data, dict):
                raise RuntimeError("Device returned config data, but it is not a JSON object.")
            buttons = data.get("buttons")
            if not isinstance(buttons, list):
                buttons = []
                data["buttons"] = buttons

            action_to_key = {
                "Start": "1",
                "Coin": "5",
                "ROM Menu": "7",
                "Open Door": "home",
                "ROM Volume Up": "8",
                "ROM Volume Down": "9",
                "Pull Plunger": "enter",
                "Left Flipper": "left shift",
                "Right Flipper": "right shift",
                "Left Magna Save": "left command" if os.sys.platform == "darwin" else "left ctrl",
                "Right Magna Save": "right command" if os.sys.platform == "darwin" else "right ctrl",
                "Quit": "escape",
            }

            written = 0
            removed_conflicts = 0
            skipped_unwritable = 0
            for idx, desc in enumerate(self.input_descs):
                if idx >= len(self.input_action_vars):
                    continue
                label = (self.input_action_vars[idx].get() or "").strip()
                if not label or label == "(not assigned)":
                    continue
                key_txt = action_to_key.get(label, "").strip()
                if not key_txt:
                    continue
                src = self._source_from_desc_for_json(desc)
                if not self._is_json_writable_source(src):
                    skipped_unwritable += 1
                    continue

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
                name_low = label.lower()
                if "left flipper" in name_low and not btn.get("name"):
                    btn["name"] = "left flipper"
                if "right flipper" in name_low and not btn.get("name"):
                    btn["name"] = "right flipper"
                written += 1

            if written <= 0:
                if skipped_unwritable > 0:
                    raise RuntimeError(
                        "Captured mappings were found, but their source types are not writable to JSON. Use GPIO/ADC mapped inputs."
                    )
                raise RuntimeError("No button mappings were selected to write.")

            merged_text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
            tmp_path = Path("/tmp") / "pico-merged-config.json"
            tmp_path.write_text(merged_text, encoding="utf-8")
            self.json_path_var.set(str(tmp_path))
            self.loaded_json_title_var.set(f"Loaded JSON: {tmp_path.name}")
            self._append_pico_log(
                f"Pico button config updated from {source_kind}: {written} mapping(s), {removed_conflicts} conflict(s) removed."
            )
            self._send_pico_config()

        self.app.run_async(task, on_error_message="Pico merge/send failed")

    def _fetch_current_pico_config_text(self):
        with contextlib.suppress(Exception):
            txt = self._vendor_get_config(file_id=0x00)
            raw = txt or ""
            extracted = self._extract_first_json_block(raw) or raw
            parsed = json.loads(extracted)
            if isinstance(parsed, dict):
                self._append_pico_log("Loaded current Pico config from vendor interface.")
                return extracted, "vendor", ""

        serial_port = self._selected_serial_port()
        if not serial_port:
            raise RuntimeError("Detect and select a Pico device first.")
        baud = max(1200, int(str(self.baud_var.get()).strip() or "115200"))
        probe_cmds = ("GET_CONFIG_JSON\n", "GET_JSON\n", "GET_CONFIG\n", "CONFIG?\n", "DUMP_JSON\n")
        transcript = []
        result = ""
        with serial.Serial(port=serial_port, baudrate=baud, timeout=0.25, write_timeout=0.5) as ser_obj:
            try:
                ser_obj.reset_input_buffer()
                ser_obj.reset_output_buffer()
            except Exception:
                pass
            for cmd in probe_cmds:
                ser_obj.write(cmd.encode("utf-8", errors="ignore"))
                ser_obj.flush()
                time.sleep(0.15)
                chunk = ser_obj.read(4096).decode("utf-8", errors="ignore")
                if chunk:
                    transcript.append(chunk)
                    maybe = self._extract_first_json_block(chunk)
                    if maybe:
                        result = maybe
                        break
            if not result:
                full = "".join(transcript)
                result = self._extract_first_json_block(full)
        if result:
            return result, f"serial:{serial_port}", ""

        fallback_path = self.json_path_var.get().strip()
        if fallback_path:
            try:
                raw = Path(fallback_path).read_text(encoding="utf-8")
                extracted = self._extract_first_json_block(raw) or raw
                parsed = json.loads(extracted)
                if isinstance(parsed, dict):
                    self._append_pico_log(
                        f"Pico did not return JSON over serial; using loaded config file as merge base: {fallback_path}"
                    )
                    return extracted, f"file:{fallback_path}", fallback_path
            except Exception:
                pass

        default_fallbacks = [
            Path("/tmp") / "pico-merged-config.json",
            self.LOCAL_CONFIG_PATH,
        ]
        for path in default_fallbacks:
            if not path.exists():
                continue
            try:
                raw = path.read_text(encoding="utf-8")
                extracted = self._extract_first_json_block(raw) or raw
                parsed = json.loads(extracted)
                if isinstance(parsed, dict) and isinstance(parsed.get("buttons"), list):
                    self._append_pico_log(
                        f"Pico did not return JSON over serial; using fallback config file as merge base: {path}"
                    )
                    return extracted, f"file:{path}", str(path)
            except Exception:
                continue
        self.after(
            0,
            lambda: messagebox.showinfo(
                "Select Existing JSON",
                "The Pico did not return a readable config over serial.\n\nSelect an existing Pico JSON file to use as the merge base.",
            ),
        )
        self.after(0, self._browse_pico_json)
        raise RuntimeError(
            "Device did not return readable JSON over serial, and no valid loaded config file was available for merge."
        )

    def _pico_button_source_label(self, desc):
        st = int((desc or {}).get("source_type", 0))
        u = int((desc or {}).get("source_unit", 0))
        p = int((desc or {}).get("source_port", 0))
        if st == 0x01:
            return f"GPIO GP{p}"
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

    def _pico_desc_key(self, desc):
        if not isinstance(desc, dict):
            return ""
        st = int(desc.get("source_type", desc.get("sourceType", desc.get("st", 0))) or 0)
        u = int(desc.get("source_unit", desc.get("sourceUnit", desc.get("u", 0))) or 0)
        p = int(desc.get("source_port", desc.get("sourcePort", desc.get("p", 0))) or 0)
        return f"0:{st}:{u}:{p}"

    def _stored_action_label_for_desc(self, desc, idx: int):
        key = self._pico_desc_key(desc)
        label = self.current_button_assignments.get(key, "").strip()
        if label:
            return label
        label = self.saved_button_assignments.get(key, "").strip()
        if label:
            return label
        return "(not assigned)"

    def _key_name_to_action_label(self, key_name: str):
        norm = self._normalize_pico_key_name(key_name)
        mapping = {
            "1": "Start",
            "5": "Coin",
            "7": "ROM Menu",
            "home": "Open Door",
            "8": "ROM Volume Up",
            "9": "ROM Volume Down",
            "enter": "Pull Plunger",
            "left shift": "Left Flipper",
            "right shift": "Right Flipper",
            "left ctrl": "Left Magna Save",
            "left command": "Left Magna Save",
            "right ctrl": "Right Magna Save",
            "right command": "Right Magna Save",
            "q": "Quit",
            "escape": "Quit",
            "esc": "Quit",
        }
        return mapping.get(norm, "")

    def _gamepad_button_to_action_label(self, button_no):
        try:
            b = int(button_no)
        except Exception:
            return ""
        mapping = {
            6: "Left Flipper",
            14: "Right Flipper",
        }
        return mapping.get(b, "")

    def _button_assignments_from_config_obj(self, data):
        assignments = {}
        if not isinstance(data, dict):
            return assignments
        buttons = data.get("buttons")
        if not isinstance(buttons, list):
            return assignments
        for b in buttons:
            if not isinstance(b, dict):
                continue
            act = b.get("action")
            src = b.get("source")
            if not isinstance(act, dict) or not isinstance(src, dict):
                continue
            act_type = self._normalize_pico_key_name(str(act.get("type", "")))
            if act_type == "key":
                label = self._key_name_to_action_label(str(act.get("key", "")))
            elif act_type == "gamepad":
                label = self._gamepad_button_to_action_label(act.get("button"))
            else:
                continue
            if not label:
                continue
            src_key = self._source_obj_to_assignment_key(src)
            if src_key:
                assignments[src_key] = label
        return assignments

    def _source_obj_to_assignment_key(self, src):
        if not isinstance(src, dict):
            return ""
        st = self._normalize_pico_key_name(str(src.get("type", "")))
        if st == "gpio":
            try:
                return f"0:{0x01}:0:{int(src.get('gp', 0))}"
            except Exception:
                return ""
        if st == "adc":
            adc_txt = str(src.get("adc", ""))
            m = re.search(r"\[(\d+)\]", adc_txt)
            if m:
                return f"0:{0x0C}:0:{int(m.group(1))}"
            return ""
        if st == "pico_input":
            try:
                return f"0:{int(src.get('source_type', 0))}:{int(src.get('source_unit', 0))}:{int(src.get('source_port', 0))}"
            except Exception:
                return ""
        return ""

    def _load_button_assignments_from_text(self, text: str):
        raw = text or ""
        extracted = self._extract_first_json_block(raw) or raw
        data = self._parse_relaxed_json_like(extracted)
        if not isinstance(data, dict):
            raise RuntimeError("Config data is not a JSON object.")
        self.current_button_assignments = self._button_assignments_from_config_obj(data)

    def _parse_relaxed_json_like(self, raw: str):
        txt = str(raw or "")
        txt = re.sub(r"/\*.*?\*/", "", txt, flags=re.S)
        txt = re.sub(r"//.*?$", "", txt, flags=re.M)
        txt = re.sub(r'(^|[{,]\s*)([A-Za-z_][A-Za-z0-9_]*)\s*:', r'\1"\2":', txt)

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
                if ch == "0" and i + 1 < len(s) and s[i + 1] in ("x", "X"):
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
        txt = re.sub(r",(\s*[}\]])", r"\1", txt)
        return json.loads(txt)

    def _load_current_button_assignments(self):
        self.current_button_assignments = {}
        loaded_path = self.json_path_var.get().strip()
        tmp_merged = str(Path("/tmp") / "pico-merged-config.json")
        try:
            txt = self._vendor_get_config(file_id=0x00)
            self._load_button_assignments_from_text(txt)
            self._append_pico_log("Loaded Pico button assignments from current device config.")
            return
        except Exception:
            pass
        try:
            serial_txt, _src, _name = self._fetch_current_pico_config_text()
            self._load_button_assignments_from_text(serial_txt)
            self._append_pico_log("Loaded Pico button assignments from device config.")
            return
        except Exception:
            pass

        if loaded_path and loaded_path != tmp_merged:
            raw = Path(loaded_path).read_text(encoding="utf-8")
            self._load_button_assignments_from_text(raw)
            self._append_pico_log(f"Loaded Pico button assignments from selected JSON: {loaded_path}")
            return

        messagebox.showinfo(
            "Select Existing JSON",
            "No valid config JSON was found on the Pico.\n\nSelect an existing Pico JSON file to load the current button assignments.",
        )
        self._browse_pico_json()
        path = self.json_path_var.get().strip()
        if not path:
            raise RuntimeError("No valid config JSON was found on the Pico, and no JSON file was selected.")
        raw = Path(path).read_text(encoding="utf-8")
        self._load_button_assignments_from_text(raw)
        self._append_pico_log(f"Loaded Pico button assignments from file: {path}")

    def _load_local_pico_button_config(self):
        self.saved_button_assignments = {}
        path = self.LOCAL_CONFIG_PATH
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return
        mappings = data.get("button_assignments", [])
        if not isinstance(mappings, list):
            return
        for item in mappings:
            if not isinstance(item, dict):
                continue
            key = str(item.get("source_key", "")).strip()
            label = str(item.get("label", "")).strip()
            if key and label:
                self.saved_button_assignments[key] = label

    def _save_local_pico_button_config(self):
        if not self.input_descs:
            messagebox.showinfo("Save Config", "Load Pico button mappings first with BUTTONS.")
            return
        mappings = []
        persisted = {}
        for idx, desc in enumerate(self.input_descs):
            if idx >= len(self.input_action_vars):
                continue
            label = (self.input_action_vars[idx].get() or "").strip()
            if not label:
                label = "(not assigned)"
            key = self._pico_desc_key(desc)
            mappings.append(
                {
                    "source_key": key,
                    "label": label,
                    "button_text": self._pico_input_row_text(desc),
                }
            )
            persisted[key] = label
        payload = {"button_assignments": mappings}
        self.LOCAL_CONFIG_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        self.saved_button_assignments = persisted
        self.bind_status_var.set(f"Saved local Pico button config to {self.LOCAL_CONFIG_PATH.name}.")
        self._append_pico_log(f"Pico local button config saved to {self.LOCAL_CONFIG_PATH}.")

    def _clear_input_rows(self):
        for child in self.input_rows_inner.winfo_children():
            child.destroy()
        self.input_rows = []
        self.input_action_vars = []
        self.input_prev_states = []
        self.input_baseline_states = []
        self.input_latched_index = -1
        self.input_latch_release_count = 0
        self.input_toggle_source_keys = set()

    def _build_input_rows(self):
        self._clear_input_rows()
        if not self.input_descs:
            ttk.Label(self.input_rows_inner, text="No logical button mappings reported by device.").pack(anchor="w")
            self._refresh_input_popup_items()
            return
        for idx, desc in enumerate(self.input_descs):
            row = ttk.Frame(self.input_rows_inner)
            row.pack(fill="x", pady=2)
            row.grid_columnconfigure(0, weight=1)
            btn = tk.Button(
                row,
                text=self._pico_input_row_text(desc),
                anchor="w",
                justify="left",
                state="disabled",
                disabledforeground="#222222",
                bg="#d9d9d9",
                relief="raised",
                width=56,
                wraplength=520,
            )
            btn.grid(row=0, column=0, sticky="ew")
            var = tk.StringVar(value=self._stored_action_label_for_desc(desc, idx))
            combo = ttk.Combobox(
                row,
                textvariable=var,
                state="readonly",
                width=22,
                values=[label for _aid, label in self.action_options],
            )
            combo.grid(row=0, column=1, sticky="e", padx=(8, 0))
            self.input_rows.append(btn)
            self.input_action_vars.append(var)
        self._refresh_input_popup_items()

    def _ensure_input_popup(self):
        if self.input_popup is not None and self.input_popup.winfo_exists():
            return self.input_popup
        dlg = tk.Toplevel(self)
        dlg.title("Active Pico Button")
        dlg.geometry("700x520")
        dlg.transient(self.winfo_toplevel())
        outer = ttk.Frame(dlg, padding=10)
        outer.pack(fill="both", expand=True)
        ttk.Label(
            outer,
            text="Detected Pico buttons. The active entry is highlighted and auto-scrolled into view.",
            justify="left",
        ).pack(anchor="w")
        body = ttk.Frame(outer)
        body.pack(fill="both", expand=True, pady=(10, 0))
        canvas = tk.Canvas(body, highlightthickness=0)
        scroll = ttk.Scrollbar(body, orient="vertical", command=canvas.yview)
        inner = ttk.Frame(canvas)
        inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        popup_window = canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(popup_window, width=max(e.width - 2, 1)))
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        btn_row = ttk.Frame(outer)
        btn_row.pack(fill="x", pady=(10, 0))
        ttk.Button(btn_row, text="Load Config", command=self._browse_pico_json).pack(side="left")
        ttk.Button(btn_row, text="Save Config", command=self._save_local_pico_button_config).pack(side="left")
        ttk.Button(btn_row, text="Send To Pico", command=self._confirm_send_pico_config).pack(side="left", padx=(8, 0))
        ttk.Button(btn_row, text="Close", command=dlg.withdraw).pack(side="right")
        self.input_popup = dlg
        self.input_popup_list = canvas
        self.input_popup_inner = inner
        self.input_popup_rows = []
        return dlg

    def _show_input_popup(self):
        dlg = self._ensure_input_popup()
        dlg.deiconify()
        dlg.lift()

    def _hide_input_popup(self):
        if self.input_popup is not None and self.input_popup.winfo_exists():
            self.input_popup.withdraw()

    def _refresh_input_popup_items(self):
        if self.input_popup_inner is None:
            return
        for child in self.input_popup_inner.winfo_children():
            child.destroy()
        self.input_popup_rows = []
        if not self.input_descs:
            ttk.Label(self.input_popup_inner, text="No logical button mappings reported by device.").pack(anchor="w")
            return
        labels = [label for _aid, label in self.action_options]
        for idx, desc in enumerate(self.input_descs):
            row = ttk.Frame(self.input_popup_inner)
            row.pack(fill="x", pady=2)
            row.grid_columnconfigure(0, weight=1)
            label = tk.Label(
                row,
                text=self._pico_input_row_text(desc),
                anchor="w",
                justify="left",
                bg="#d9d9d9",
                fg="#222222",
                width=56,
                wraplength=520,
                relief="solid",
                bd=1,
                padx=6,
                pady=4,
            )
            label.grid(row=0, column=0, sticky="ew")
            if idx >= len(self.input_action_vars):
                self.input_action_vars.append(tk.StringVar(value=self._stored_action_label_for_desc(desc, idx)))
            combo = ttk.Combobox(
                row,
                textvariable=self.input_action_vars[idx],
                state="readonly",
                width=22,
                values=labels,
            )
            combo.grid(row=0, column=1, sticky="e", padx=(8, 0))
            self.input_popup_rows.append(label)

    def _set_popup_active_index(self, active_index: int):
        if not self.input_popup_rows:
            return
        if self._popup_flash_after is not None:
            with contextlib.suppress(Exception):
                self.after_cancel(self._popup_flash_after)
            self._popup_flash_after = None
        for label in self.input_popup_rows:
            with contextlib.suppress(Exception):
                label.configure(bg="#d9d9d9", fg="#222222")
        count = len(self.input_popup_rows)
        if 0 <= int(active_index) < count:
            idx = int(active_index)
            with contextlib.suppress(Exception):
                self.input_popup_rows[idx].configure(bg="#16a34a", fg="#03140a")
            if self.input_popup_list is not None:
                with contextlib.suppress(Exception):
                    target = self.input_popup_rows[idx].winfo_y()
                    total = max(self.input_popup_inner.winfo_height(), 1)
                    self.input_popup_list.yview_moveto(max(0.0, min(1.0, target / total)))
            self._popup_flash_after = self.after(180, self._clear_popup_highlight)

    def _clear_popup_highlight(self):
        self._popup_flash_after = None
        if not self.input_popup_rows:
            return
        for label in self.input_popup_rows:
            with contextlib.suppress(Exception):
                label.configure(bg="#d9d9d9", fg="#222222")

    def _desc_source_key(self, desc):
        try:
            st = int((desc or {}).get("source_type", -1))
            su = int((desc or {}).get("source_unit", -1))
            sp = int((desc or {}).get("source_port", -1))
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

    def _refresh_input_toggle_sources_from_assignments(self):
        self.input_toggle_source_keys = set()
        path = self.json_path_var.get().strip()
        if path:
            with contextlib.suppress(Exception):
                raw = Path(path).read_text(encoding="utf-8")
                extracted = self._extract_first_json_block(raw) or raw
                data = self._parse_relaxed_json_like(extracted)
                buttons = data.get("buttons") if isinstance(data, dict) else None
                if isinstance(buttons, list):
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
                            self.input_toggle_source_keys.add(key)
        self.input_toggle_source_keys.add((0x01, 0, 5))
        self.input_toggle_source_keys.add((0x0A, 0, 5))

    def _is_toggle_input_desc(self, desc):
        key = self._desc_source_key(desc)
        if key in self.input_toggle_source_keys:
            return True
        try:
            return int((desc or {}).get("index", -1)) == 6 and int((desc or {}).get("source_port", -1)) == 5
        except Exception:
            return False

    def _apply_input_states(self, states):
        count = min(len(self.input_descs), len(states))
        curr = [int(states[i]) if i < len(states) else 0 for i in range(count)]
        if len(self.input_baseline_states) != count:
            self.input_baseline_states = list(curr)
        prev = self.input_prev_states if len(self.input_prev_states) == count else [0] * count
        changed = [i for i in range(count) if curr[i] != prev[i]]
        pressed = []
        for i in range(count):
            desc = self.input_descs[i]
            if self._is_toggle_input_desc(desc):
                if i in changed:
                    pressed.append(i)
            else:
                if curr[i] != self.input_baseline_states[i]:
                    pressed.append(i)
        active_index = -1
        if 0 <= int(self.input_latched_index) < count:
            li = int(self.input_latched_index)
            li_is_toggle = self._is_toggle_input_desc(self.input_descs[li])
            if li_is_toggle:
                if li in changed:
                    active_index = li
                    self.input_latch_release_count = 0
                else:
                    self.input_latched_index = -1
                    self.input_latch_release_count = 0
            elif pressed:
                active_index = li
                self.input_latch_release_count = 0
            else:
                self.input_latch_release_count += 1
                if self.input_latch_release_count < int(self.input_release_polls_required):
                    active_index = li
                else:
                    self.input_latched_index = -1
                    self.input_latch_release_count = 0

        if active_index < 0:
            if len(pressed) == 1:
                active_index = pressed[0]
            elif len(pressed) > 1:
                changed_pressed = [i for i in changed if i in pressed]
                active_index = changed_pressed[0] if changed_pressed else pressed[0]
            else:
                active_index = -1
            self.input_latched_index = active_index if active_index >= 0 else -1
            self.input_latch_release_count = 0

        for index in range(count):
            pressed_now = index == active_index
            self.input_states[index] = 1 if pressed_now else 0
            self._update_input_button(index, pressed_now)
        row_count = min(len(states), len(self.input_rows))
        for index in range(row_count):
            row = self.input_rows[index]
            row.configure(text=self._pico_input_row_text(self.input_descs[index]))
            if index == active_index:
                row.configure(bg="#16a34a", disabledforeground="#03140a")
            else:
                row.configure(bg="#d9d9d9", disabledforeground="#222222")
        self.input_prev_states = curr
        self._set_popup_active_index(active_index)

    def _update_input_button(self, index: int, pressed: bool):
        return

    def _set_input_monitor_status(self, text: str):
        self.input_status_label.configure(text=text)

    def _set_plunger_percent(self, pct: int):
        value = max(0, min(100, int(pct)))
        self.plunger_bar.configure(value=value)
        self.plunger_value_label.configure(text=f"{value}%")

    def _dump_pico_button_debug(self):
        if not self._ensure_pyusb_loaded():
            messagebox.showwarning("Dump Buttons", "PyUSB backend is unavailable in this runtime.")
            return

        def task():
            descs = self._vendor_query_button_descs()
            states = self._vendor_query_button_states()
            assignments = {}
            ignored = []
            source_label = "(none)"
            with contextlib.suppress(Exception):
                txt, source_kind, _name = self._fetch_current_pico_config_text()
                source_label = source_kind or source_label
                extracted = self._extract_first_json_block(txt) or txt
                data = self._parse_relaxed_json_like(extracted)
                if isinstance(data, dict):
                    assignments = self._button_assignments_from_config_obj(data)
                    buttons = data.get("buttons")
                    if isinstance(buttons, list):
                        for item in buttons:
                            if not isinstance(item, dict):
                                continue
                            act = item.get("action")
                            src = item.get("source")
                            if not isinstance(act, dict) or not isinstance(src, dict):
                                continue
                            src_key = self._source_obj_to_assignment_key(src)
                            if not src_key:
                                ignored.append(f"unkeyed source={src} action={act}")
                                continue
                            act_type = self._normalize_pico_key_name(str(act.get('type', '')))
                            if act_type == "key" and self._key_name_to_action_label(str(act.get("key", ""))):
                                continue
                            if act_type == "gamepad" and self._gamepad_button_to_action_label(act.get("button")):
                                continue
                            ignored.append(f"source={src} action={act}")

            lines = [
                "=== Pico Button Debug ===",
                f"Descriptor count from vendor API: {len(descs)}",
                f"State byte count from vendor API: {len(states)}",
                f"Config assignment source: {source_label}",
                f"Recognized config assignments: {len(assignments)}",
                f"Ignored config button mappings: {len(ignored)}",
                "",
            ]
            for desc in descs:
                idx = int(desc.get("index", 0))
                raw = int(states[idx - 1]) if 0 <= idx - 1 < len(states) else -1
                src_key = self._pico_desc_key(desc)
                assigned = assignments.get(src_key, "(not assigned)")
                lines.append(
                    f"#{idx:02d} src={int(desc.get('source_type', 0))}:{int(desc.get('source_unit', 0))}:{int(desc.get('source_port', 0))} "
                    f"label={self._pico_button_source_label(desc)} active_high={int(desc.get('source_active_high', 1))} "
                    f"raw={raw} assigned={assigned}"
                )
            if ignored:
                lines.extend(["", "Ignored mappings:"])
                lines.extend(f"- {item}" for item in ignored)
            text = "\n".join(lines)
            self.after(0, self._append_pico_log, text)
            self.after(0, lambda: self._show_text_dialog("Pico Button Debug", text))

        self.app.run_async(task, on_error_message="Pico button debug failed")

    @classmethod
    def _ensure_pyusb_loaded(cls):
        if cls._pyusb_attempted:
            return cls._usb_core is not None and cls._usb_util is not None
        cls._pyusb_attempted = True
        try:
            import usb.core as _usb_core
            import usb.util as _usb_util
        except Exception:
            cls._usb_core = None
            cls._usb_util = None
        else:
            cls._usb_core = _usb_core
            cls._usb_util = _usb_util
        return cls._usb_core is not None and cls._usb_util is not None

    def _pinscape_status_text(self, code: int):
        name = self.PINSCAPE_VENDOR_STATUS.get(int(code), "UNKNOWN")
        return f"{name} ({int(code)})"

    def _next_vendor_token(self):
        tok = int(self.__class__._vendor_token) & 0xFFFFFFFF
        self.__class__._vendor_token = ((tok + 1) & 0xFFFFFFFF) or 1
        return tok

    def _open_selected_pico_vendor_usb(self):
        if not self._ensure_pyusb_loaded():
            raise RuntimeError("PyUSB backend is unavailable in this runtime.")
        usb_core = self.__class__._usb_core
        usb_util = self.__class__._usb_util

        selected = self._selected_pico_device()
        if not selected:
            raise RuntimeError("No Pico device selected. Click Detect first.")

        def parse_hex(value):
            txt = str(value or "").strip().lower()
            if txt.startswith("0x"):
                txt = txt[2:]
            try:
                return int(txt, 16)
            except Exception:
                return 0

        vid = parse_hex(selected.get("vendor", ""))
        pid = parse_hex(selected.get("product", ""))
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

        if selected_intf is None or ep_out is None or ep_in is None:
            with contextlib.suppress(Exception):
                usb_util.dispose_resources(dev)
            raise RuntimeError("No Pinscape vendor bulk interface found on selected device.")

        intf_num = int(selected_intf.bInterfaceNumber)
        last_exc = None
        for _ in range(10):
            try:
                with contextlib.suppress(Exception):
                    if dev.is_kernel_driver_active(intf_num):
                        dev.detach_kernel_driver(intf_num)
                usb_util.claim_interface(dev, intf_num)
                return dev, intf_num, ep_out.bEndpointAddress, ep_in.bEndpointAddress
            except Exception as exc:
                last_exc = exc
                if "Resource busy" not in str(exc) and "[Errno 16]" not in str(exc):
                    raise
                with contextlib.suppress(Exception):
                    usb_util.dispose_resources(dev)
                time.sleep(0.25)
                devices = list(usb_core.find(find_all=True, idVendor=vid, idProduct=pid) or [])
                if not devices:
                    continue
                dev = devices[0]
                if serial_hint:
                    for cand in devices:
                        with contextlib.suppress(Exception):
                            if (cand.serial_number or "").strip().lower() == serial_hint:
                                dev = cand
                                break
                with contextlib.suppress(Exception):
                    dev.set_configuration()
        raise RuntimeError(str(last_exc) if last_exc else "Resource busy")

    def _vendor_read_exact(self, dev, ep_in_addr: int, nbytes: int, timeout_ms: int):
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

    def _vendor_send_request(self, dev, ep_out_addr: int, ep_in_addr: int, cmd: int, args: bytes, xfer_out: bytes):
        args = bytes(args or b"")
        xfer_out = bytes(xfer_out or b"")
        if len(args) > 16:
            raise RuntimeError(f"Vendor request args too large: {len(args)} > 16.")

        token = self._next_vendor_token()
        args16 = args + bytes(16 - len(args))
        xfer_len = len(xfer_out) & 0xFFFF
        checksum = (~((token + (cmd & 0xFF) + xfer_len) & 0xFFFFFFFF)) & 0xFFFFFFFF
        req = struct.pack("<IIBBH16s", token, checksum, cmd & 0xFF, len(args), xfer_len, args16)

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
            resp_raw = self._vendor_read_exact(dev, ep_in_addr, 28, 1200)
            resp_token, resp_cmd, _args_size, status, xfer_bytes, _reserved, _args16 = struct.unpack(
                "<IBBHHH16s", resp_raw
            )
            if int(resp_token) != token:
                if xfer_bytes:
                    _ = self._vendor_read_exact(dev, ep_in_addr, int(xfer_bytes), 1200)
                continue
            if int(resp_cmd) != (cmd & 0xFF):
                raise RuntimeError(f"Vendor reply mismatch: cmd=0x{resp_cmd:02x}, expected 0x{cmd & 0xFF:02x}.")
            xfer_in = b""
            if xfer_bytes:
                xfer_in = self._vendor_read_exact(dev, ep_in_addr, int(xfer_bytes), 2000)
            return int(status), xfer_in

        raise RuntimeError("Vendor reply mismatch: no matching reply token.")

    def _vendor_query_button_states(self):
        cmd_buttons = 0x10
        subcmd_query_states = 0x82
        dev = None
        intf_num = None
        usb_util = self.__class__._usb_util
        try:
            dev, intf_num, ep_out, ep_in = self._open_selected_pico_vendor_usb()
            stat, xfer_in = self._vendor_send_request(dev, ep_out, ep_in, cmd_buttons, bytes([subcmd_query_states]), b"")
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

    def _vendor_query_button_descs(self):
        cmd_buttons = 0x10
        subcmd_query_descs = 0x81
        dev = None
        intf_num = None
        usb_util = self.__class__._usb_util
        try:
            dev, intf_num, ep_out, ep_in = self._open_selected_pico_vendor_usb()
            stat, xfer_in = self._vendor_send_request(dev, ep_out, ep_in, cmd_buttons, bytes([subcmd_query_descs]), b"")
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
        _cb, ofs_desc, cb_desc, num_desc, _ofs_dev, _cb_dev, _num_dev, _r0 = struct.unpack("<HHHHHHHH", xfer_in[:16])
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

    def _vendor_query_plunger_reading(self):
        cmd_plunger = 0x0F
        subcmd_query_reading = 0x81
        dev = None
        intf_num = None
        usb_util = self.__class__._usb_util
        try:
            dev, intf_num, ep_out, ep_in = self._open_selected_pico_vendor_usb()
            stat, xfer_in = self._vendor_send_request(dev, ep_out, ep_in, cmd_plunger, bytes([subcmd_query_reading]), b"")
            if stat != 0:
                raise RuntimeError(f"Vendor plunger query failed: {self._pinscape_status_text(stat)}.")
        finally:
            if dev is not None and usb_util is not None:
                with contextlib.suppress(Exception):
                    if intf_num is not None:
                        usb_util.release_interface(dev, intf_num)
                with contextlib.suppress(Exception):
                    usb_util.dispose_resources(dev)

        if len(xfer_in) < 20:
            raise RuntimeError("Vendor plunger reading reply too short.")
        raw_pos = struct.unpack_from("<I", xfer_in, 4)[0]
        z = struct.unpack_from("<h", xfer_in, 16)[0]
        return int(raw_pos) if int(raw_pos) > 0 else max(0, int(z))

    def _vendor_set_output_test_mode(self, enable: bool, timeout_ms: int = 0):
        cmd_outputs = 0x11
        subcmd_test_mode = 0x02
        args = struct.pack("<BBHI", subcmd_test_mode, 1 if enable else 0, 0, int(timeout_ms) & 0xFFFFFFFF)
        dev = None
        intf_num = None
        usb_util = self.__class__._usb_util
        try:
            dev, intf_num, ep_out, ep_in = self._open_selected_pico_vendor_usb()
            stat, _ = self._vendor_send_request(dev, ep_out, ep_in, cmd_outputs, args, b"")
            if stat != 0:
                raise RuntimeError(f"Vendor output test mode failed: {self._pinscape_status_text(stat)}.")
        finally:
            if dev is not None and usb_util is not None:
                with contextlib.suppress(Exception):
                    if intf_num is not None:
                        usb_util.release_interface(dev, intf_num)
                with contextlib.suppress(Exception):
                    usb_util.dispose_resources(dev)

    def _vendor_set_logical_output_port(self, port: int, level: int):
        cmd_outputs = 0x11
        subcmd_set_port = 0x01
        p = max(1, min(255, int(port)))
        v = max(0, min(255, int(level)))
        dev = None
        intf_num = None
        usb_util = self.__class__._usb_util
        try:
            dev, intf_num, ep_out, ep_in = self._open_selected_pico_vendor_usb()
            attempts = [(p, v)]
            if p > 1:
                attempts.append((p - 1, v))
            last = None
            for pp, vv in attempts:
                args = bytes([subcmd_set_port, pp & 0xFF, vv & 0xFF])
                stat, _ = self._vendor_send_request(dev, ep_out, ep_in, cmd_outputs, args, b"")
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

    def _vendor_put_config(self, raw_text: str, file_id: int = 0x00):
        payload = (raw_text or "").encode("utf-8", errors="ignore")
        page_size = 4096
        n_pages = (len(payload) + page_size - 1) // page_size
        crc = zlib.crc32(payload) & 0xFFFFFFFF
        cmd_config = 0x06
        subcmd_put = 0x02
        status_retry_ok = 17
        dev = None
        intf_num = None
        usb_util = self.__class__._usb_util
        try:
            dev, intf_num, ep_out, ep_in = self._open_selected_pico_vendor_usb()
            start_args = struct.pack("<BBHHHI", subcmd_put, file_id & 0xFF, 0xFFFF, n_pages, 0, crc)
            stat, _ = self._vendor_send_request(dev, ep_out, ep_in, cmd_config, start_args, b"")
            if stat != 0:
                raise RuntimeError(f"Vendor config start failed: {self._pinscape_status_text(stat)}.")
            for page_no in range(n_pages):
                start = page_no * page_size
                chunk = payload[start : start + page_size]
                args = struct.pack("<BBHHHI", subcmd_put, file_id & 0xFF, page_no, n_pages, 0, crc)
                accepted = False
                for attempt in range(4):
                    stat, _ = self._vendor_send_request(dev, ep_out, ep_in, cmd_config, args, chunk)
                    if stat == 0:
                        accepted = True
                        break
                    if stat == status_retry_ok and attempt > 0:
                        accepted = True
                        break
                    if attempt >= 3:
                        raise RuntimeError(
                            f"Vendor config page {page_no + 1}/{n_pages} failed: {self._pinscape_status_text(stat)}."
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

    def _vendor_get_config(self, file_id: int = 0x00):
        cmd_config = 0x06
        subcmd_get = 0x01
        status_ok = 0
        status_eof = 13
        status_not_found = 16
        dev = None
        intf_num = None
        usb_util = self.__class__._usb_util
        chunks = []
        try:
            dev, intf_num, ep_out, ep_in = self._open_selected_pico_vendor_usb()
            page_no = 0
            while True:
                args = struct.pack("<BBHHHI", subcmd_get, file_id & 0xFF, page_no, 0, 0, 0)
                stat, xfer_in = self._vendor_send_request(dev, ep_out, ep_in, cmd_config, args, b"")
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
        return b"".join(chunks).decode("utf-8", errors="replace")

    def _vendor_reset_normal(self):
        dev = None
        intf_num = None
        usb_util = self.__class__._usb_util
        try:
            dev, intf_num, ep_out, ep_in = self._open_selected_pico_vendor_usb()
            self._vendor_send_request(dev, ep_out, ep_in, 0x04, bytes([0x01]), b"")
        finally:
            if dev is not None and usb_util is not None:
                with contextlib.suppress(Exception):
                    if intf_num is not None:
                        usb_util.release_interface(dev, intf_num)
                with contextlib.suppress(Exception):
                    usb_util.dispose_resources(dev)

    def _choose_input_device(self, devices=None):
        devices = list(devices or joystick_devices())
        current = self.input_device_var.get().strip()
        if current and current in devices:
            return current
        for path in devices:
            low = path.lower()
            if "pinscape" in low or "pico" in low or "rp2040" in low:
                return path
        if devices:
            return devices[0]
        return ""

    def _stop_input_monitor(self):
        if self._input_monitor_start_after is not None:
            with contextlib.suppress(Exception):
                self.after_cancel(self._input_monitor_start_after)
            self._input_monitor_start_after = None
        self.input_monitor_running = False
        self.input_monitor_device = ""
        self._set_input_monitor_status("Stopped")
        for index in range(len(self.input_buttons)):
            self.input_states[index] = 0
            self._update_input_button(index, False)
        for row in self.input_rows:
            row.configure(bg="#d9d9d9", disabledforeground="#222222")
        self.input_prev_states = []
        self.input_baseline_states = []
        self.input_latched_index = -1
        self.input_latch_release_count = 0
        self._set_popup_active_index(-1)
        self._hide_input_popup()
        self._append_pico_log("Pico input monitor stopped.")

    def _start_input_monitor(self):
        if self._input_monitor_start_after is not None:
            with contextlib.suppress(Exception):
                self.after_cancel(self._input_monitor_start_after)
        self._input_monitor_start_after = None
        if not self._ensure_pyusb_loaded():
            self._set_input_monitor_status("PyUSB missing")
            self._append_pico_log("Pico input monitor failed: PyUSB backend unavailable.")
            return
        self.input_monitor_running = True
        device_label = self._pico_device_label(self._selected_pico_device() or {})
        self.input_monitor_device = device_label
        self._set_input_monitor_status(f"Running ({device_label})")

        def task():
            try:
                self._load_current_button_assignments()
                descs = None
                last_busy = None
                for _ in range(18):
                    try:
                        descs = self._vendor_query_button_descs()
                        break
                    except Exception as exc:
                        if "Resource busy" not in str(exc) and "[Errno 16]" not in str(exc):
                            raise
                        last_busy = exc
                        self.after(0, self._set_input_monitor_status, "Waiting for Pico USB...")
                        time.sleep(0.3)
                if descs is None:
                    raise RuntimeError(str(last_busy) if last_busy else "Resource busy")
                self.input_descs = list(descs)
                self._refresh_input_toggle_sources_from_assignments()
                self.after(
                    0,
                    self._append_pico_log,
                    f"Pico input tester loaded: {len(self.input_descs)} logical button(s).",
                )
                self.after(0, self._build_input_rows)
                while self.input_monitor_running:
                    states = None
                    last_busy = None
                    for _ in range(10):
                        try:
                            states = self._vendor_query_button_states()
                            break
                        except Exception as exc:
                            if "Resource busy" not in str(exc) and "[Errno 16]" not in str(exc):
                                raise
                            last_busy = exc
                            self.after(0, self._set_input_monitor_status, "Waiting for Pico USB...")
                            time.sleep(0.2)
                    if states is None:
                        raise RuntimeError(str(last_busy) if last_busy else "Resource busy")
                    self.after(0, self._set_input_monitor_status, f"Running ({device_label})")
                    self.after(0, self._apply_input_states, list(states))
                    with contextlib.suppress(Exception):
                        sample = self._vendor_query_plunger_reading()
                        pct = max(0, min(100, int(round((max(0, int(sample)) / 65535.0) * 100.0))))
                        self.after(0, self._set_plunger_percent, pct)
                    time.sleep(0.12)
            except Exception as exc:
                self.after(0, self._set_input_monitor_status, "Stopped (error)")
                self.after(0, self._append_pico_log, f"Pico input monitor error: {exc}")
                self.input_monitor_running = False

        self.app.run_async(task, on_error_message="Pico input monitor failed")

    def create_udev_rule(self):
        try:
            dev = self._selected_pico_device()
            if not dev:
                raise RuntimeError("Detect and select a Pico device first.")
            vendor = dev.get("vendor", "")
            product = dev.get("product", "")
            vendor_int = int(str(vendor).lower().replace("0x", ""), 16)
            product_int = int(str(product).lower().replace("0x", ""), 16)
            rule_text = WemosTab._build_udev_rule_text(
                f"pico-{Path(str(dev.get('serial_port', '') or dev.get('path', 'pico'))).name}",
                vendor=vendor_int,
                product=product_int,
                serial_text=str(dev.get("serial", "") or "").strip(),
                subsystems=["usb", "tty"],
            )
            WemosTab._write_udev_rule_file(
                self,
                f"pico-{Path(str(dev.get('serial_port', '') or dev.get('path', 'pico'))).name}",
                rule_text,
            )
        except Exception as exc:
            messagebox.showwarning("Create Udev Rule", f"Failed to create Pico udev rule.\n\n{exc}")


class ArnozTab(BaseTab):
    title = "Arnoz"
    PRODUCT_URL = "https://shop.arnoz.com/"
    DOCS_URL = "https://shop.arnoz.com/laboratoire/tag/english/"
    _usb_core = None
    _usb_util = None
    _pyusb_attempted = False

    def __init__(self, master, app, **kwargs):
        super().__init__(master, app, **kwargs)
        self.detected_devices = []
        self.device_var = tk.StringVar()
        self.detect_status_var = tk.StringVar(value="Not Detected")
        self.transport_var = tk.StringVar(value="hid")
        self.serial_port_var = tk.StringVar()
        self.serial_baud_var = tk.StringVar(value="115200")
        self.board_var = tk.StringVar(value="moslight16")
        self.pulse_ms_var = tk.StringVar(value="300")
        self.first_output_var = tk.StringVar(value="1")
        self.cmd102_ext_var = tk.StringVar(value="1")
        self.cmd102_b1_var = tk.StringVar(value="0")
        self.cmd102_b2_var = tk.StringVar(value="128")
        self.cmd102_val_var = tk.StringVar(value="255")
        self.port_buttons = []
        self._arnoz_profile_initialized = False
        self.arnoz_usb_out_disabled = False
        self.output_popup = None
        self.output_popup_inner = None
        self.preview_image = None

        hero = ttk.Frame(self)
        hero.pack(fill="x")

        overview = ttk.LabelFrame(hero, text="Arnoz Overview", padding=12)
        overview.pack(side="left", fill="both", expand=True)
        ttk.Label(
            overview,
            text=(
                "Arnoz controller boards are commonly used for output expansion in pincab builds, with USB HID and serial transport options depending on the board. "
                "Use this tab to detect supported boards and test individual ports."
            ),
            justify="left",
            wraplength=640,
        ).pack(anchor="w")
        overview_actions = ttk.Frame(overview)
        overview_actions.pack(fill="x", pady=(12, 0))
        ttk.Button(overview_actions, text="Open Shop", command=lambda: self._open_url(self.PRODUCT_URL)).pack(side="left")
        ttk.Button(overview_actions, text="Open Arnoz Resources", command=lambda: self._open_url(self.DOCS_URL)).pack(
            side="left", padx=(8, 0)
        )
        overview_actions_2 = ttk.Frame(overview)
        overview_actions_2.pack(fill="x", pady=(8, 0))
        ttk.Button(overview_actions_2, text="Test Outputs", command=self._show_output_popup).pack(side="left")
        ttk.Button(overview_actions_2, text="All On", command=lambda: self._set_all_outputs(True)).pack(side="left", padx=(8, 0))
        ttk.Button(overview_actions_2, text="All Off", command=lambda: self._set_all_outputs(False)).pack(side="left", padx=(8, 0))
        ttk.Button(overview_actions_2, text="Sequence Test", command=self._sequence_test).pack(side="left", padx=(8, 0))

        preview_box = ttk.LabelFrame(hero, text="Preview", padding=6)
        preview_box.pack(side="left", anchor="n", padx=(10, 0))
        self.preview_canvas = tk.Canvas(
            preview_box,
            width=280,
            height=170,
            bg="#20252b",
            highlightthickness=1,
            highlightbackground="#4c5562",
        )
        self.preview_canvas.pack()

        top_row = ttk.Frame(self)
        top_row.pack(fill="x", pady=(10, 0))

        detect_box = ttk.LabelFrame(top_row, text="Arnoz USB Detection", padding=8)
        detect_box.pack(side="left", fill="x", expand=True)

        detect_row = ttk.Frame(detect_box)
        detect_row.pack(fill="x")
        ttk.Button(detect_row, text="Detect Arnoz USB", command=self.refresh).pack(side="left")
        ttk.Button(detect_row, text="Create Udev Rule", command=self.create_udev_rule).pack(side="left", padx=(8, 0))
        status_row = ttk.Frame(detect_box)
        status_row.pack(fill="x", pady=(8, 0))
        ttk.Label(status_row, text="Status:").pack(side="left")
        self.detect_status_label = ttk.Label(status_row, textvariable=self.detect_status_var)
        self.detect_status_label.pack(side="left", padx=(8, 0))
        self._set_detect_status(False)

        self.device_combo = ttk.Combobox(detect_box, textvariable=self.device_var, state="readonly")
        self.device_combo.pack(fill="x", pady=(8, 6))
        self.device_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_device_selected())

        transport_row = ttk.Frame(detect_box)
        transport_row.pack(fill="x")
        ttk.Label(transport_row, text="Transport").pack(side="left")
        self.transport_combo = ttk.Combobox(
            transport_row,
            textvariable=self.transport_var,
            state="readonly",
            width=12,
            values=("hid", "serial"),
        )
        self.transport_combo.pack(side="left", padx=(8, 16))
        ttk.Label(transport_row, text="Serial Port").pack(side="left")
        self.serial_port_combo = ttk.Combobox(transport_row, textvariable=self.serial_port_var, state="readonly", width=34)
        self.serial_port_combo.pack(side="left", padx=(8, 16))
        ttk.Label(transport_row, text="Baud").pack(side="left")
        ttk.Spinbox(transport_row, from_=1200, to=4000000, textvariable=self.serial_baud_var, width=10).pack(side="left", padx=(8, 0))

        self.info = tk.Text(detect_box, height=9, wrap="word")
        self.info.pack(fill="x", pady=(8, 0))
        self.info.insert("1.0", "Arnoz info: click Detect Arnoz USB, then choose a board profile and transport.")

        self._load_preview()

        test_box = ttk.LabelFrame(self, text="Board Port Test", padding=8)
        test_box.pack(fill="both", expand=True, pady=(10, 0))

        board_row = ttk.Frame(test_box)
        board_row.pack(fill="x")
        ttk.Label(board_row, text="Board").pack(side="left")
        self.board_combo = ttk.Combobox(
            board_row,
            textvariable=self.board_var,
            state="readonly",
            width=30,
            values=tuple(self._board_profiles().keys()),
        )
        self.board_combo.pack(side="left", padx=(8, 16))
        self.board_combo.bind("<<ComboboxSelected>>", lambda _e: self._refresh_port_buttons())
        ttk.Label(board_row, text="Pulse (ms)").pack(side="left")
        ttk.Spinbox(board_row, from_=20, to=5000, textvariable=self.pulse_ms_var, width=8).pack(side="left", padx=(8, 16))
        ttk.Label(board_row, text="First DOF Output").pack(side="left")
        ttk.Spinbox(
            board_row,
            from_=1,
            to=128,
            textvariable=self.first_output_var,
            width=6,
            command=self._refresh_port_buttons,
        ).pack(side="left", padx=(8, 0))

        act_row = ttk.Frame(test_box)
        act_row.pack(fill="x", pady=(8, 0))
        ttk.Button(act_row, text="Test Outputs", command=self._show_output_popup).pack(side="left")

        self.note_var = tk.StringVar(value="")
        ttk.Label(test_box, textvariable=self.note_var, foreground="#666666", wraplength=900, justify="left").pack(anchor="w", pady=(8, 0))

        self._refresh_serial_ports()
        self._refresh_port_buttons()

    def _board_profiles(self):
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
                "label": "MOS'LIGHT (5 RGB + Strobe, 16 ports)",
                "note": "MOS'LIGHT official map: LED1=1-2-3, LED2=4-5-6, LED3=7-8-9, LED4=10-11-12, LED5=13-14-15, STROBE=16.",
                "ports": moslight_ports,
                "max_port": 16,
            },
            "walter16": {
                "label": "Walter Driver v1 (16 PWM ports)",
                "note": "Walter Driver v1: 16 PWM outputs.",
                "ports": [(n, f"WALTER OUT{n:02d}") for n in range(1, 17)],
                "max_port": 16,
            },
            "mos8": {
                "label": "MOS8 (8 outputs)",
                "note": "MOS8 daughter card profile: 8 high-power toy outputs.",
                "ports": [(n, f"MOS8 OUT{n}") for n in range(1, 9)],
                "max_port": 8,
            },
            "mos4": {
                "label": "MOS4 (4 outputs)",
                "note": "MOS4 daughter card profile: 4 high-power toy outputs.",
                "ports": [(n, f"MOS4 OUT{n}") for n in range(1, 5)],
                "max_port": 4,
            },
            "minimos4": {
                "label": "MiniMOS4 (4 outputs)",
                "note": "MiniMOS4 daughter card profile: 4 low-current toy outputs.",
                "ports": [(n, f"MiniMOS4 OUT{n}") for n in range(1, 5)],
                "max_port": 4,
            },
            "dudecab16": {
                "label": "Dude's Cab + 1 Walter (16 outputs)",
                "note": "Dude's Cab uses Walter extensions for classic toy outputs. This profile tests one 16-output extension block.",
                "ports": [(n, f"DUDE/WALTER OUT{n:02d}") for n in range(1, 17)],
                "max_port": 16,
            },
        }

    def _profile(self):
        key = self.board_var.get().strip() or "moslight16"
        return self._board_profiles().get(key) or self._board_profiles()["moslight16"]

    def _profile_key(self):
        return self.board_var.get().strip() or "moslight16"

    def _set_detect_status(self, detected: bool, detail: str = ""):
        if detected:
            self.detect_status_var.set(f"Detected: {detail}" if detail else "Detected")
            self.detect_status_label.configure(foreground="#0a7a0a")
        else:
            self.detect_status_var.set("Not Detected")
            self.detect_status_label.configure(foreground="#a00000")

    def _load_preview(self):
        c = self.preview_canvas
        c.delete("all")
        image_path = asset_path("arnoz.png")
        if image_path.exists():
            try:
                image = tk.PhotoImage(file=str(image_path))
                width = max(image.width(), 1)
                height = max(image.height(), 1)
                scale = max((width + 279) // 280, (height + 159) // 160, 1)
                if scale > 1:
                    image = image.subsample(scale, scale)
                self.preview_image = image
                c.create_image(140, 85, image=image)
                return
            except Exception:
                pass
        c.create_text(140, 85, text="Arnoz\npreview", fill="#f0f3f7", font=("TkDefaultFont", 12, "bold"))

    def _looks_like_arnoz_usb_device(self, dev):
        name = (dev.get("name", "") or "").lower()
        manufacturer = (dev.get("manufacturer", "") or "").lower()
        path = (dev.get("path", "") or "").lower()
        vendor = normalize_usb_id_token(dev.get("vendor", ""))
        product = normalize_usb_id_token(dev.get("product", ""))
        haystack = f"{name} {manufacturer} {path}"
        if any(token in haystack for token in ("arnoz", "dudecab", "dude's cab", "dude cab", "dude", "walter", "moslight", "mos-light", "mos8", "mos4", "minimos4")):
            return True
        if (vendor, product) == ("0x2e8a", "0x106f"):
            return True
        if any(token in haystack for token in ("pinscape", "pico", "rp2040", "raspberry pi")):
            return False
        if vendor == "0x1209" and product == "0xeaeb":
            return False
        return False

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
            out.append(
                {
                    "name": fields.get("HID_NAME", "HID Device") or "HID Device",
                    "vendor": f"0x{int(m.group(1), 16) & 0xFFFF:04x}",
                    "product": f"0x{int(m.group(2), 16) & 0xFFFF:04x}",
                    "serial": fields.get("HID_UNIQ", "") or "Unknown",
                    "manufacturer": "Unknown",
                    "path": f"/dev/{Path(hidraw).name}",
                }
            )
        return out

    def _device_label(self, dev):
        name = dev.get("name", "Unknown")
        vendor = normalize_usb_id_token(dev.get("vendor", "")) or "unknown"
        product = normalize_usb_id_token(dev.get("product", "")) or "unknown"
        serial_text = str(dev.get("serial", "") or "").strip() or "Unknown"
        return f"{name} [{vendor}:{product}] SN={serial_text}"

    def _infer_role(self, dev):
        haystack = f"{dev.get('name', '')} {dev.get('manufacturer', '')} {dev.get('path', '')}".lower()
        if "dude" in haystack or "dudecab" in haystack:
            return "Dude's Cab main controller (USB host)"
        if "walter" in haystack:
            return "Walter Driver controller (USB host)"
        if "moslight" in haystack or "mos-light" in haystack:
            return "MOS'LIGHT board (direct USB)"
        return "LEDWiz-compatible host controller"

    def _device_score(self, dev):
        haystack = f"{dev.get('name', '')} {dev.get('manufacturer', '')} {dev.get('path', '')}".lower()
        score = 0
        if any(token in haystack for token in ("arnoz", "dudecab", "dude's cab", "dude cab", "walter", "moslight", "mos-light", "mos8", "mos4", "minimos4")):
            score += 100
        if str(dev.get("path", "")).strip().startswith("/dev/hidraw"):
            score += 20
        if str(dev.get("serial_port", "")).strip():
            score += 10
        if any(token in haystack for token in ("led-wiz", "ledwiz", "ggg", "groovy game gear")):
            score -= 20
        return score

    def _on_device_selected(self):
        selected = self._selected_device()
        if not selected:
            return
        port = str(selected.get("serial_port", "") or "").strip()
        if port:
            self.serial_port_var.set(port)
        if self.output_popup is not None and self.output_popup.winfo_exists():
            self._refresh_port_buttons()

    def _refresh_serial_ports(self):
        ports = serial_ports()
        ordered = sorted(
            ports,
            key=lambda p: (
                0 if any(token in p.lower() for token in ("arnoz", "dudescab", "dude", "walter", "mos")) else 1,
                0 if "/dev/serial/by-id/" in p.lower() else 1,
                p.lower(),
            ),
        )
        self.serial_port_combo["values"] = ordered
        current = self.serial_port_var.get().strip()
        selected = self._selected_device()
        selected_port = str((selected or {}).get("serial_port", "") or "").strip()
        preferred = selected_port or self._preferred_arnoz_serial_port(selected)
        if preferred and preferred in ordered:
            self.serial_port_var.set(preferred)
        elif current and current in ordered:
            self.serial_port_var.set(current)
        elif ordered:
            self.serial_port_var.set(ordered[0])
        else:
            self.serial_port_var.set("")

    def _preferred_arnoz_serial_port(self, selected=None):
        selected = selected or self._selected_device()
        ports = list(self.serial_port_combo["values"]) or serial_ports()
        if not ports:
            return ""
        for port in ports:
            low = port.lower()
            if "/dev/serial/by-id/" in low and any(token in low for token in ("arnoz", "dudescab", "dude", "walter", "mos")):
                return port
        if selected:
            selected_port = str(selected.get("serial_port", "") or "").strip()
            if selected_port:
                return selected_port
        for port in ports:
            low = port.lower()
            if any(token in low for token in ("arnoz", "dudescab", "dude", "walter", "mos")):
                return port
        return ports[0]

    def refresh(self):
        devices = [
            dev
            for dev in collect_usb_devices_by_tokens(["arnoz", "dude", "walter", "moslight", "mos8", "mos4", "ledwiz", "led-wiz", "ggg", "groovy game gear"])
            if self._looks_like_arnoz_usb_device(dev)
        ]
        for dev in self._collect_hid_devices_linux():
            if not self._looks_like_arnoz_usb_device(dev):
                continue
            key = (dev.get("path", ""), dev.get("vendor", ""), dev.get("product", ""), dev.get("serial", ""))
            if any((d.get("path", ""), d.get("vendor", ""), d.get("product", ""), d.get("serial", "")) == key for d in devices):
                continue
            devices.append(dev)
        port_details = collect_serial_port_details()
        for dev in devices:
            port = match_serial_port_for_device(dev, port_details)
            if port:
                dev["serial_port"] = port
        deduped = []
        seen_index = {}
        for dev in devices:
            vendor = normalize_usb_id_token(dev.get("vendor", ""))
            product = normalize_usb_id_token(dev.get("product", ""))
            serial_key = serial_norm(dev.get("serial", ""))
            serial_port = str(dev.get("serial_port", "") or "").strip().lower()
            path = str(dev.get("path", "") or "").strip().lower()
            if serial_key and serial_key != "unknown":
                key = (vendor, product, serial_key)
            elif serial_port:
                key = (vendor, product, serial_port)
            else:
                name_key = re.sub(r"\s+", " ", f"{dev.get('name', '')} {dev.get('manufacturer', '')}".strip().lower())
                key = (vendor, product, name_key)
            idx = seen_index.get(key)
            if idx is None:
                seen_index[key] = len(deduped)
                deduped.append(dev)
                continue
            keep = deduped[idx]
            if self._device_score(dev) > self._device_score(keep):
                deduped[idx] = dev
        if len(deduped) > 1:
            collapsed = []
            seen_vendor_product = {}
            for dev in deduped:
                key = (
                    normalize_usb_id_token(dev.get("vendor", "")),
                    normalize_usb_id_token(dev.get("product", "")),
                )
                idx = seen_vendor_product.get(key)
                if idx is None:
                    seen_vendor_product[key] = len(collapsed)
                    collapsed.append(dev)
                    continue
                keep = collapsed[idx]
                if self._device_score(dev) > self._device_score(keep):
                    collapsed[idx] = dev
            deduped = collapsed
        devices = sorted(deduped, key=lambda d: (-self._device_score(d), self._device_label(d).lower()))
        self.detected_devices = devices
        labels = [self._device_label(dev) for dev in devices]
        self.device_combo["values"] = labels
        if labels:
            self.device_combo.current(0)
            self.device_var.set(labels[0])
            self._set_detect_status(True, f"{len(labels)} device(s)")
        else:
            self.device_var.set("")
            self._set_detect_status(False)
        self._refresh_serial_ports()
        self.info.delete("1.0", "end")
        if not devices:
            self.info.insert("1.0", "No Arnoz/LEDWiz-compatible USB devices found.")
            self.log("Arnoz detect: no matching USB/HID device found.")
            return
        lines = [
            "Topology note:",
            "- USB detection can identify the main host controller (Dude's Cab/Walter).",
            "- Walter daughter cards (MOS'LIGHT/MOS8/MOS4) are usually not independently USB-visible.",
            "- Select the board profile in the dropdown to test downstream port maps.",
            "",
        ]
        for idx, dev in enumerate(devices, 1):
            lines.append(
                f"[{idx}] {self._device_label(dev)}\n"
                f"  Role: {self._infer_role(dev)}\n"
                f"  Path: {dev.get('path', 'Unknown')}\n"
                f"  Serial Port: {dev.get('serial_port', '') or '(none)'}"
            )
        self.info.insert("1.0", "\n\n".join(lines))
        self._on_device_selected()
        self.log(f"Arnoz detect: found {len(devices)} matching USB device(s).")

    def _selected_device(self):
        idx = self.device_combo.current()
        if 0 <= idx < len(self.detected_devices):
            return self.detected_devices[idx]
        label = self.device_var.get().strip()
        for dev in self.detected_devices:
            if self._device_label(dev) == label:
                return dev
        return self.detected_devices[0] if self.detected_devices else None

    def _transport_mode(self):
        mode = self.transport_var.get().strip().lower()
        return mode if mode in ("hid", "serial") else "hid"

    def _open_serial(self):
        if serial is None:
            raise RuntimeError("pyserial is missing in this runtime.")
        selected = self._selected_device()
        port = str((selected or {}).get("serial_port", "") or "").strip()
        if not port:
            port = self.serial_port_var.get().strip()
        if not port or (selected and port == "/dev/ttyACM0" and str(selected.get("serial_port", "") or "").strip()):
            port = self._preferred_arnoz_serial_port(selected)
        if not port:
            raise RuntimeError("No serial ports detected.")
        self.serial_port_var.set(port)
        baud = max(1200, int(str(self.serial_baud_var.get()).strip() or "115200"))
        self.log(f"Arnoz serial open: port={port} baud={baud}")
        ser = serial.Serial(
            port=port,
            baudrate=baud,
            timeout=0.05,
            write_timeout=0.2,
            inter_byte_timeout=0,
            rtscts=False,
            dsrdtr=False,
        )
        self.log(f"Arnoz serial open ok: port={port}")
        return ser, port

    def _find_hidraw_path(self, selected):
        vendor = str(selected.get("vendor", "") or "").lower().replace("0x", "")
        product = str(selected.get("product", "") or "").lower().replace("0x", "")
        preferred = str(selected.get("path", "") or "").strip()
        if preferred.startswith("/dev/hidraw") and os.path.exists(preferred):
            return preferred
        for sys_hidraw in sorted(Path("/sys/class/hidraw").glob("hidraw*")):
            uevent = sys_hidraw / "device" / "uevent"
            try:
                text = uevent.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            hid_id = ""
            for line in text.splitlines():
                if line.startswith("HID_ID="):
                    hid_id = line.split("=", 1)[1].strip()
                    break
            match = re.match(r"^[0-9A-Fa-f]{4}:([0-9A-Fa-f]{8}):([0-9A-Fa-f]{8})$", hid_id)
            if not match:
                continue
            vid = f"{int(match.group(1), 16) & 0xFFFF:04x}"
            pid = f"{int(match.group(2), 16) & 0xFFFF:04x}"
            if vid == vendor and pid == product:
                return f"/dev/{sys_hidraw.name}"
        raise RuntimeError("No matching Linux hidraw device found for selected Arnoz device.")

    def _send_ledwiz_mask(self, mask32: int):
        selected = self._selected_device()
        if not selected:
            raise RuntimeError("No Arnoz board selected. Click Detect first.")
        hidraw_path = self._find_hidraw_path(selected)
        b0 = mask32 & 0xFF
        b1 = (mask32 >> 8) & 0xFF
        b2 = (mask32 >> 16) & 0xFF
        b3 = (mask32 >> 24) & 0xFF
        pba_reports = [bytes([0x00] + ([49] * 8)) for _ in range(4)]
        sba_report = bytes([0x00, 0x40, b0, b1, b2, b3, 0x00, 0x00, 0x00])
        fd = os.open(hidraw_path, os.O_RDWR)
        try:
            if not self._arnoz_profile_initialized:
                for report in pba_reports:
                    os.write(fd, report)
                self._arnoz_profile_initialized = True
            os.write(fd, sba_report)
        finally:
            os.close(fd)

    @classmethod
    def _ensure_pyusb_loaded(cls):
        if cls._pyusb_attempted:
            return cls._usb_core is not None and cls._usb_util is not None
        cls._pyusb_attempted = True
        try:
            import usb.core as _usb_core
            import usb.util as _usb_util
        except Exception:
            cls._usb_core = None
            cls._usb_util = None
        else:
            cls._usb_core = _usb_core
            cls._usb_util = _usb_util
        return cls._usb_core is not None and cls._usb_util is not None

    def _open_selected_arnoz_usb(self):
        if not self._ensure_pyusb_loaded():
            raise RuntimeError("PyUSB backend is unavailable in this runtime.")
        usb_core = self.__class__._usb_core
        usb_util = self.__class__._usb_util

        selected = self._selected_device()
        if not selected:
            raise RuntimeError("No Arnoz board selected. Click Detect first.")

        def parse_hex(value):
            txt = str(value or "").strip().lower()
            if txt.startswith("0x"):
                txt = txt[2:]
            try:
                return int(txt, 16)
            except Exception:
                return 0

        vid = parse_hex(selected.get("vendor", ""))
        pid = parse_hex(selected.get("product", ""))
        serial_hint = str(selected.get("serial", "") or "").strip().lower()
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
        out_eps = []
        claimed = []
        for intf in cfg:
            intf_num = int(intf.bInterfaceNumber)
            with contextlib.suppress(Exception):
                if dev.is_kernel_driver_active(intf_num):
                    dev.detach_kernel_driver(intf_num)
            with contextlib.suppress(Exception):
                usb_util.claim_interface(dev, intf_num)
                claimed.append(intf_num)
            for ep in intf:
                if usb_util.endpoint_direction(ep.bEndpointAddress) == usb_util.ENDPOINT_OUT:
                    out_eps.append(int(ep.bEndpointAddress))
        out_eps = sorted(set(out_eps))
        if not out_eps:
            with contextlib.suppress(Exception):
                usb_util.dispose_resources(dev)
            raise RuntimeError("No USB OUT endpoints found on selected Arnoz device.")
        return dev, claimed, out_eps

    def _arnoz_usb_out_frame(self, ext: int, b1: int, b2: int, value: int):
        body = bytes([int(ext) & 0xFF, int(b1) & 0xFF, int(b2) & 0xFF, int(value) & 0xFF])
        frame = bytes([0x03, 0x66, 0x00, 0x01, 0x04]) + body
        if len(frame) < 64:
            frame += b"\x00" * (64 - len(frame))
        return body, frame

    def _send_cmd102_usb_exact_opened(self, dev, out_eps, ext: int, b1: int, b2: int, value: int):
        body, frame = self._arnoz_usb_out_frame(ext, b1, b2, value)
        ordered = []
        if 0x03 in out_eps:
            ordered.append(0x03)
        for ep in out_eps:
            if ep not in ordered:
                ordered.append(ep)
        last_err = None
        for ep in ordered:
            try:
                self.log(f"Arnoz exact USB OUT try: ep=0x{int(ep):02x} len={len(frame)} body={[int(b) for b in body]}")
                dev.write(ep, frame, timeout=400)
                self.log(f"Arnoz exact USB OUT ok: ep=0x{int(ep):02x} len={len(frame)}")
                return
            except Exception as exc:
                last_err = exc
                self.log(f"Arnoz exact USB OUT miss: ep=0x{int(ep):02x} err={exc}")
        if last_err is not None:
            raise last_err
        raise RuntimeError("Arnoz exact USB OUT failed.")

    def _close_arnoz_usb(self, dev, claimed):
        usb_util = self.__class__._usb_util
        if dev is None or usb_util is None:
            return
        for intf_num in claimed:
            with contextlib.suppress(Exception):
                usb_util.release_interface(dev, intf_num)
        with contextlib.suppress(Exception):
            usb_util.dispose_resources(dev)

    def _send_cmd102_usb_exact(self, ext: int, b1: int, b2: int, value: int):
        if self.arnoz_usb_out_disabled:
            raise RuntimeError("Arnoz USB OUT disabled for this session.")
        dev = None
        claimed = []
        try:
            dev, claimed, out_eps = self._open_selected_arnoz_usb()
            self._send_cmd102_usb_exact_opened(dev, out_eps, ext, b1, b2, value)
        finally:
            self._close_arnoz_usb(dev, claimed)

    def _send_cmd102_hid(self, ext: int, b1: int, b2: int, value: int):
        selected = self._selected_device()
        if not selected:
            raise RuntimeError("No Arnoz board selected. Click Detect first.")
        hidraw_path = self._find_hidraw_path(selected)
        body = bytes([int(ext) & 0xFF, int(b1) & 0xFF, int(b2) & 0xFF, int(value) & 0xFF])
        reports = []
        # Mirror the original app's broader Cmd102 fallback matrix.
        # DudesCab normally prefers RID 3 / CMD 102, but some firmware routes
        # respond only on alternate report or command IDs.
        for cmd_id in (102, 5, 115):
            for report_id in (3, 4, 5, 0):
                for part_idx, part_count in ((0, 1), (1, 0)):
                    reports.append(
                        bytes([report_id & 0xFF, cmd_id & 0xFF, part_idx & 0xFF, part_count & 0xFF, len(body) & 0xFF]) + body
                    )
        uniq = []
        seen = set()
        for rep in reports:
            if rep in seen:
                continue
            seen.add(rep)
            uniq.append(rep)
        self.log(f"Arnoz HID Cmd102 TX: path={hidraw_path} body={[int(b) for b in body]} variants={len(uniq)}")
        fd = os.open(hidraw_path, os.O_RDWR)
        try:
            for rep in uniq:
                self.log(
                    "Arnoz HID Cmd102 frame: "
                    + f"rid={int(rep[0])} cmd={int(rep[1])} part={int(rep[2])}:{int(rep[3])} len={int(rep[4])}"
                )
                os.write(fd, rep)
        finally:
            os.close(fd)

    def _global_port(self, local_port: int):
        first_output = max(1, min(128, int(str(self.first_output_var.get()).strip() or "1")))
        return max(1, min(128, first_output + int(local_port) - 1))

    def _port_to_cmd102_mask(self, local_port: int):
        p = max(1, min(16, int(local_port)))
        idx = p - 1
        if idx < 8:
            return (1 << idx), 0
        return 0, (1 << (idx - 8))

    def _refresh_port_buttons(self):
        if self.output_popup_inner is None:
            return
        for child in self.output_popup_inner.winfo_children():
            child.destroy()
        self.port_buttons = []
        profile = self._profile()
        columns = 3
        for index, (local_port, label) in enumerate(profile["ports"]):
            global_port = self._global_port(local_port)
            btn = tk.Button(
                self.output_popup_inner,
                text=f"{label} ({global_port})",
                width=24,
                command=lambda lp=local_port, title=label: self._pulse_port(lp, title),
            )
            btn.grid(row=index // columns, column=index % columns, padx=4, pady=4, sticky="ew")
            self.port_buttons.append(btn)
        for col in range(columns):
            self.output_popup_inner.grid_columnconfigure(col, weight=1)
        end_output = self._global_port(int(profile["max_port"]))
        self.note_var.set(
            profile["note"]
            + f"\nCurrent mapping: local ports 1-{int(profile['max_port'])} -> DOF outputs "
            + f"{self._global_port(1)}-{end_output}."
        )

    def _ensure_output_popup(self):
        if self.output_popup is not None and self.output_popup.winfo_exists():
            return self.output_popup
        dlg = tk.Toplevel(self)
        dlg.title("Arnoz Output Tester")
        dlg.geometry("980x760")
        dlg.transient(self.winfo_toplevel())

        outer = ttk.Frame(dlg, padding=10)
        outer.pack(fill="both", expand=True)
        ttk.Label(
            outer,
            text="Mapped Arnoz outputs for the selected board profile. Use the main tab for board, transport, and Cmd102 settings.",
            justify="left",
        ).pack(anchor="w")

        body = ttk.Frame(outer)
        body.pack(fill="both", expand=True, pady=(10, 0))
        canvas = tk.Canvas(body, highlightthickness=0)
        scroll = ttk.Scrollbar(body, orient="vertical", command=canvas.yview)
        inner = ttk.Frame(canvas)
        inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        popup_window = canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(popup_window, width=max(e.width - 2, 1)))
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        btn_row = ttk.Frame(outer)
        btn_row.pack(fill="x", pady=(10, 0))
        ttk.Button(btn_row, text="Close", command=dlg.withdraw).pack(side="right")

        self.output_popup = dlg
        self.output_popup_inner = inner
        return dlg

    def _show_output_popup(self):
        dlg = self._ensure_output_popup()
        self._refresh_port_buttons()
        dlg.deiconify()
        dlg.lift()
        with contextlib.suppress(Exception):
            dlg.focus_force()
        self.log(f"Arnoz output tester opened: board={self._profile_key()} transport={self._transport_mode()}")

    def _send_cmd102_serial(self, ext: int, b1: int, b2: int, value: int):
        body = bytes([int(ext) & 0xFF, int(b1) & 0xFF, int(b2) & 0xFF, int(value) & 0xFF])
        frames = [bytes([3, 102, 0, 1, len(body)]) + body, bytes([3, 102, 1, 0, len(body)]) + body]
        ser_obj, port = self._open_serial()
        try:
            for frame in frames:
                ser_obj.write(frame)
                ser_obj.flush()
            self.log(f"Arnoz SERIAL TX: port={port} cmd=102 body={[int(b) for b in body]}")
        finally:
            with contextlib.suppress(Exception):
                ser_obj.close()

    def _set_local_output_state(self, local_port: int, on: bool):
        global_port = self._global_port(local_port)
        profile_uses_cmd102 = self._profile_key() in {"moslight16", "walter16", "mos8", "mos4", "minimos4", "dudecab16"}
        if self._transport_mode() == "serial":
            b1, b2 = self._port_to_cmd102_mask(local_port)
            self._send_cmd102_serial(int(self.cmd102_ext_var.get() or "1"), b1, b2, 255 if on else 0)
            return "serial"
        if profile_uses_cmd102:
            b1, b2 = self._port_to_cmd102_mask(local_port)
            try:
                self._send_cmd102_usb_exact(int(self.cmd102_ext_var.get() or "1"), b1, b2, 255 if on else 0)
                return "usb-out-cmd102"
            except Exception as exc:
                self.log(f"Arnoz exact USB OUT fallback to HID Cmd102: {exc}")
            try:
                self._send_cmd102_hid(int(self.cmd102_ext_var.get() or "1"), b1, b2, 255 if on else 0)
                return "hid-cmd102"
            except PermissionError as exc:
                if self.serial_port_var.get().strip():
                    self.log(f"Arnoz HID permission denied on {self._selected_device().get('path', '')}; falling back to serial Cmd102: {exc}")
                    self._send_cmd102_serial(int(self.cmd102_ext_var.get() or "1"), b1, b2, 255 if on else 0)
                    return "serial-fallback"
                raise
        try:
            self._set_mask_output(global_port, on)
            return "hid"
        except PermissionError as exc:
            if self.serial_port_var.get().strip():
                self.log(f"Arnoz HID permission denied on {self._selected_device().get('path', '')}; falling back to serial Cmd102: {exc}")
                b1, b2 = self._port_to_cmd102_mask(local_port)
                self._send_cmd102_serial(int(self.cmd102_ext_var.get() or "1"), b1, b2, 255 if on else 0)
                return "serial-fallback"
            raise

    def _set_mask_output(self, global_port: int, on: bool):
        mask = 1 << (max(1, min(32, int(global_port))) - 1)
        self._send_ledwiz_mask(mask if on else 0)

    def _pulse_port(self, local_port: int, label: str):
        pulse_ms = max(20, min(5000, int(str(self.pulse_ms_var.get()).strip() or "300")))
        global_port = self._global_port(local_port)
        self.log(f"Arnoz output click: {label} local={local_port} global={global_port}")

        def task():
            try:
                self.log(f"Arnoz output pulse start: {label} local={local_port} global={global_port}")
                mode_used = None
                profile_uses_cmd102 = self._profile_key() in {"moslight16", "walter16", "mos8", "mos4", "minimos4", "dudecab16"}
                if self._transport_mode() != "serial" and profile_uses_cmd102:
                    ext = int(self.cmd102_ext_var.get() or "1")
                    b1, b2 = self._port_to_cmd102_mask(local_port)
                    dev = None
                    claimed = []
                    try:
                        dev, claimed, out_eps = self._open_selected_arnoz_usb()
                        self._send_cmd102_usb_exact_opened(dev, out_eps, ext, b1, b2, 255)
                        time.sleep(pulse_ms / 1000.0)
                        self._send_cmd102_usb_exact_opened(dev, out_eps, ext, b1, b2, 0)
                        mode_used = "usb-out-cmd102"
                    finally:
                        self._close_arnoz_usb(dev, claimed)
                else:
                    mode_used = self._set_local_output_state(local_port, True)
                    time.sleep(pulse_ms / 1000.0)
                    self._set_local_output_state(local_port, False)
                self.log(f"Arnoz test complete: {label} local={local_port} global={global_port} mode={mode_used}")
            except Exception as exc:
                self.after(0, lambda: messagebox.showwarning("Arnoz Output Test", f"Failed to pulse output port {global_port}.\n\n{exc}"))
                raise

        self.app.run_async(task, on_error_message=f"Arnoz test FAIL on port {global_port}")

    def _set_all_outputs(self, on: bool):
        profile = self._profile()
        max_local = int(profile["max_port"])
        first_output = self._global_port(1)
        last_output = self._global_port(max_local)
        if self._transport_mode() == "hid" and (first_output < 1 or last_output > 32):
            messagebox.showwarning("Arnoz Output Test", f"Current mapped range is DOF outputs {first_output}-{last_output}.\nHID all on/off supports mapped outputs within 1-32 only.")
            return

        def task():
            try:
                mode_used = None
                if self._transport_mode() == "hid":
                    try:
                        mask = 0
                        if on:
                            for local in range(1, max_local + 1):
                                mask |= 1 << (self._global_port(local) - 1)
                        self._send_ledwiz_mask(mask)
                        mode_used = "hid"
                    except PermissionError as exc:
                        if not self.serial_port_var.get().strip():
                            raise
                        self.log(f"Arnoz HID permission denied on {self._selected_device().get('path', '')}; falling back to serial Cmd102: {exc}")
                if mode_used is None:
                    value = 255 if on else 0
                    ext = int(self.cmd102_ext_var.get() or "1")
                    for local in range(1, max_local + 1):
                        b1, b2 = self._port_to_cmd102_mask(local)
                        self._send_cmd102_serial(ext, b1, b2, value)
                    mode_used = "serial" if self._transport_mode() == "serial" else "serial-fallback"
                self.log(f"Arnoz: mapped outputs {first_output}-{last_output} set {'ON' if on else 'OFF'} via {mode_used}.")
            except Exception as exc:
                self.after(0, lambda: messagebox.showwarning("Arnoz Output Test", f"Failed to set outputs {first_output}-{last_output} {'on' if on else 'off'}.\n\n{exc}"))
                raise

        self.app.run_async(task, on_error_message=f"Arnoz all-{'on' if on else 'off'} failed")

    def _sequence_test(self):
        ports = [local for local, _label in self._profile()["ports"]]

        def task():
            self.log(f"Arnoz sequence test: locals={ports} mode={self._transport_mode().upper()} START")
            try:
                for idx, local in enumerate(ports, 1):
                    self.log(f"Arnoz sequence step {idx}/{len(ports)} ON: local={local} global={self._global_port(local)}")
                    self._set_local_output_state(local, True)
                    time.sleep(max(0.03, int(self.pulse_ms_var.get() or '300') / 1000.0))
                    self._set_local_output_state(local, False)
                    self.log(f"Arnoz sequence step {idx}/{len(ports)} OFF: local={local} global={self._global_port(local)}")
                    time.sleep(0.08)
                self.log("Arnoz sequence test: DONE")
            except Exception as exc:
                self.after(0, lambda: messagebox.showwarning("Arnoz Sequence Test", f"Sequence failed.\n\n{exc}"))
                raise

        self.app.run_async(task, on_error_message="Arnoz sequence test failed")

    def _pulse_cmd102(self):
        ext = int(str(self.cmd102_ext_var.get()).strip() or "1")
        b1 = int(str(self.cmd102_b1_var.get()).strip() or "0")
        b2 = int(str(self.cmd102_b2_var.get()).strip() or "128")
        val = int(str(self.cmd102_val_var.get()).strip() or "255")
        pulse_ms = max(20, min(5000, int(str(self.pulse_ms_var.get()).strip() or "300")))

        def task():
            try:
                self.log(f"Arnoz Cmd102 pulse: [{ext},{b1},{b2},{val}]")
                self._send_cmd102_serial(ext, b1, b2, val)
                time.sleep(max(0.03, pulse_ms / 1000.0))
                self._send_cmd102_serial(ext, b1, b2, 0)
            except Exception as exc:
                self.after(0, lambda: messagebox.showwarning("Arnoz Cmd102", f"Failed to send Cmd102 pulse.\n\n{exc}"))
                raise

        self.app.run_async(task, on_error_message="Arnoz Cmd102 failed")

    def _sweep_cmd102(self):
        patterns = [(1, 0, 128, 255), (1, 0, 64, 255), (1, 128, 0, 255), (1, 64, 0, 255)]
        pulse_ms = max(20, min(5000, int(str(self.pulse_ms_var.get()).strip() or "300")))

        def task():
            try:
                self.log("Arnoz Cmd102 sweep: START")
                for idx, (ext, b1, b2, val) in enumerate(patterns, 1):
                    self.log(f"Arnoz Cmd102 sweep step {idx}/{len(patterns)} ON: [{ext},{b1},{b2},{val}]")
                    self._send_cmd102_serial(ext, b1, b2, val)
                    time.sleep(max(0.04, pulse_ms / 1000.0))
                    self.log(f"Arnoz Cmd102 sweep step {idx}/{len(patterns)} OFF: [{ext},{b1},{b2},0]")
                    self._send_cmd102_serial(ext, b1, b2, 0)
                    time.sleep(0.08)
                self.log("Arnoz Cmd102 sweep: DONE")
                self.after(0, lambda: messagebox.showinfo("Arnoz Cmd102 Sweep", "Sweep finished.\n\nDid any MOS'LIGHT output blink?"))
            except Exception as exc:
                self.after(0, lambda: messagebox.showwarning("Arnoz Cmd102 Sweep", f"Sweep failed.\n\n{exc}"))
                raise

        self.app.run_async(task, on_error_message="Arnoz Cmd102 sweep failed")

    def create_udev_rule(self):
        try:
            selected = self._selected_device()
            if not selected:
                raise RuntimeError("Detect and select an Arnoz device first.")
            vendor = int(str(selected.get("vendor", "0")).lower().replace("0x", "") or "0", 16)
            product = int(str(selected.get("product", "0")).lower().replace("0x", "") or "0", 16)
            serial_text = str(selected.get("serial", "") or "").strip()
            subsystems = ["usb"]
            port = str(selected.get("serial_port", "") or self.serial_port_var.get().strip())
            if port:
                subsystems.append("tty")
            rule_text = self._build_udev_rule_text(
                f"arnoz-{self._device_label(selected)}",
                vendor=vendor,
                product=product,
                serial_text=serial_text,
                subsystems=subsystems + ["hidraw"],
            )
            self._write_udev_rule_file(f"arnoz-{self._device_label(selected)}", rule_text)
        except Exception as exc:
            messagebox.showwarning("Create Udev Rule", f"Failed to create Arnoz udev rule.\n\n{exc}")


class SainsmartTab(BaseTab):
    title = "Sainsmart"
    PRODUCT_URL = "https://www.sainsmart.com/products/8-channel-12v-usb-relay-module?_pos=3&_psq=relay++8&_ss=e&_v=1.0"
    DOCS_URL = "https://www.sainsmart.com/"
    _pyftdi_attempted = False
    _Ftdi = None
    _GpioAsyncController = None
    DEFAULT_SERIAL = "0x0403:0x6001:12345678"
    CABINET_XML_PATH = Path.home() / ".local" / "share" / "VPinballX" / "10.8" / "directoutputconfig" / "cabinet.xml"

    def __init__(self, master, app, **kwargs):
        super().__init__(master, app, **kwargs)
        self.detect_status_var = tk.StringVar(value="Not Detected")
        self.device_var = tk.StringVar()
        self.enabled_var = tk.BooleanVar(value=False)
        self.controller_name_var = tk.StringVar(value="Sainsmart 1")
        self.serial_var = tk.StringVar(value=self.DEFAULT_SERIAL)
        self.id_var = tk.StringVar(value="0")
        self.ledwiz_var = tk.StringVar(value="40")
        self.active_low_var = tk.BooleanVar(value=False)
        self.pulse_ms_var = tk.StringVar(value="150")
        self.detected_devices = []
        self.sainsmart_memory_state = None
        self.channel_vars = [tk.StringVar() for _ in range(8)]
        self.output_name_vars = [tk.StringVar() for _ in range(8)]
        self.output_popup = None
        self.output_popup_inner = None
        self.preview_image = None

        hero = ttk.Frame(self)
        hero.pack(fill="x")

        overview = ttk.LabelFrame(hero, text="Sainsmart Overview", padding=12)
        overview.pack(side="left", fill="both", expand=True)
        ttk.Label(
            overview,
            text=(
                "Sainsmart FTDI relay boards are often used as simple on/off output controllers for contactors, knockers, and other cabinet toys. "
                "Use this tab to detect the relay board, map outputs, and export matching cabinet.xml settings."
            ),
            justify="left",
            wraplength=640,
        ).pack(anchor="w")
        overview_actions = ttk.Frame(overview)
        overview_actions.pack(fill="x", pady=(12, 0))
        ttk.Button(overview_actions, text="Open Product Page", command=lambda: self._open_url(self.PRODUCT_URL)).pack(side="left")
        ttk.Button(overview_actions, text="Open Sainsmart Site", command=lambda: self._open_url(self.DOCS_URL)).pack(
            side="left", padx=(8, 0)
        )

        preview_box = ttk.LabelFrame(hero, text="Preview", padding=6)
        preview_box.pack(side="left", anchor="n", padx=(10, 0))
        self.preview_canvas = tk.Canvas(
            preview_box,
            width=280,
            height=170,
            bg="#20252b",
            highlightthickness=1,
            highlightbackground="#4c5562",
        )
        self.preview_canvas.pack()

        top_row = ttk.Frame(self)
        top_row.pack(fill="x", pady=(10, 0))

        detect_box = ttk.LabelFrame(top_row, text="Sainsmart Controller", padding=8)
        detect_box.pack(side="left", fill="x", expand=True)

        detect_row = ttk.Frame(detect_box)
        detect_row.pack(fill="x")
        ttk.Button(detect_row, text="Detect FTDI USB", command=self.refresh).pack(side="left")
        ttk.Button(detect_row, text="Create Udev Rule", command=self.create_udev_rule).pack(side="left", padx=(8, 0))
        ttk.Button(detect_row, text="View cabinet.xml", command=self._show_xml_log).pack(side="left", padx=(8, 0))
        status_row = ttk.Frame(detect_box)
        status_row.pack(fill="x", pady=(8, 0))
        ttk.Label(status_row, text="Status:").pack(side="left")
        self.detect_status_label = ttk.Label(status_row, textvariable=self.detect_status_var)
        self.detect_status_label.pack(side="left", padx=(8, 0))
        ttk.Checkbutton(status_row, text="Save state for cabinet.xml", variable=self.enabled_var).pack(side="right")
        self._set_detect_status(False)

        self.device_combo = ttk.Combobox(detect_box, textvariable=self.device_var, state="readonly")
        self.device_combo.pack(fill="x", pady=(8, 6))
        self.device_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_device_selected())

        form = ttk.Frame(detect_box)
        form.pack(fill="x")
        ttk.Label(form, text="Controller Name").grid(row=0, column=0, sticky="w", pady=(4, 0))
        ttk.Entry(form, textvariable=self.controller_name_var, width=24).grid(row=0, column=1, sticky="ew", padx=(8, 16), pady=(4, 0))
        ttk.Label(form, text="SerialNumber").grid(row=0, column=2, sticky="w", pady=(4, 0))
        ttk.Entry(form, textvariable=self.serial_var, width=32).grid(row=0, column=3, sticky="ew", padx=(8, 0), pady=(4, 0))
        ttk.Label(form, text="LedWiz Number").grid(row=1, column=0, sticky="w", pady=(4, 0))
        ttk.Spinbox(form, from_=1, to=255, textvariable=self.ledwiz_var, width=8).grid(row=1, column=1, sticky="w", padx=(8, 16), pady=(4, 0))
        ttk.Checkbutton(form, text="Active Low", variable=self.active_low_var).grid(row=1, column=2, sticky="w", pady=(4, 0))
        ttk.Label(form, text="Pulse (ms)").grid(row=2, column=0, sticky="w", pady=(4, 0))
        ttk.Spinbox(form, from_=20, to=5000, textvariable=self.pulse_ms_var, width=8).grid(row=2, column=1, sticky="w", padx=(8, 16), pady=(4, 0))
        ttk.Button(form, text="Test Outputs", command=self._show_output_popup).grid(row=2, column=3, sticky="w", padx=(8, 0), pady=(4, 0))
        form.grid_columnconfigure(1, weight=1)
        form.grid_columnconfigure(3, weight=1)

        self._load_preview()

        assign_box = ttk.LabelFrame(self, text="Output Assignments", padding=8)
        assign_box.pack(fill="x", pady=(10, 0))
        for idx in range(8):
            row = ttk.Frame(assign_box)
            row.pack(fill="x", pady=2)
            ttk.Button(row, text=f"Port {idx + 1}", width=10, command=lambda n=idx + 1: self._test_output_port(n)).pack(side="left")
            combo = ttk.Combobox(row, textvariable=self.output_name_vars[idx], state="readonly", values=SAINSMART_OUTPUT_CHOICES)
            combo.pack(side="left", fill="x", expand=True, padx=(8, 0))

        info_box = ttk.LabelFrame(self, text="Sainsmart Info", padding=8)
        info_box.pack(fill="both", expand=True, pady=(10, 0))
        self.info = tk.Text(info_box, height=10, wrap="word")
        self.info.pack(fill="both", expand=True)

    @classmethod
    def _ensure_pyftdi_loaded(cls):
        if cls._pyftdi_attempted:
            return cls._Ftdi is not None and cls._GpioAsyncController is not None
        cls._pyftdi_attempted = True
        try:
            from pyftdi.ftdi import Ftdi as _Ftdi
            from pyftdi.gpio import GpioAsyncController as _GpioAsyncController
        except Exception:
            cls._Ftdi = None
            cls._GpioAsyncController = None
        else:
            cls._Ftdi = _Ftdi
            cls._GpioAsyncController = _GpioAsyncController
        return cls._Ftdi is not None and cls._GpioAsyncController is not None

    def _set_detect_status(self, detected: bool, detail: str = ""):
        if detected:
            self.detect_status_var.set(f"Detected: {detail}" if detail else "Detected")
            self.detect_status_label.configure(foreground="#0a7a0a")
        else:
            self.detect_status_var.set("Not Detected")
            self.detect_status_label.configure(foreground="#a00000")

    def _load_preview(self):
        c = self.preview_canvas
        c.delete("all")
        for filename in ("Sainsmart.png", "sainsmart.png", "Sainsmart.jpg", "sainsmart.jpg"):
            image_path = asset_path(filename)
            if not image_path.exists():
                continue
            try:
                image = tk.PhotoImage(file=str(image_path))
                width = max(image.width(), 1)
                height = max(image.height(), 1)
                scale = max((width + 279) // 280, (height + 159) // 160, 1)
                if scale > 1:
                    image = image.subsample(scale, scale)
                self.preview_image = image
                c.create_image(140, 85, image=image)
                return
            except Exception:
                continue
        c.create_text(140, 85, text="Sainsmart\npreview", fill="#f0f3f7", font=("TkDefaultFont", 12, "bold"))

    def _default_channel_names(self, controller_name: str):
        base = controller_name.strip() or "Sainsmart 1"
        return [f"{base}.{idx:02d}" for idx in range(1, 9)]

    def _default_output_names(self):
        return ["Select"] * 8

    def _current_channel_names(self, controller_name: str):
        fallback = self._default_channel_names(controller_name)
        channels = []
        for idx, var in enumerate(self.output_name_vars):
            value = str(var.get() or "").strip()
            if not value or value == "Select":
                value = fallback[idx] if idx < len(fallback) else f"{controller_name}.{idx + 1:02d}"
            channels.append(value)
        return channels

    def _normalize_id(self, token: str):
        txt = str(token or "").strip().lower()
        if not txt or txt == "unknown":
            return ""
        txt = txt.split()[0]
        if txt.startswith("0x"):
            return txt
        if all(ch in "0123456789abcdef" for ch in txt):
            return f"0x{int(txt, 16):04x}"
        return txt

    def _usb_id_to_int(self, token: str, default: int):
        txt = self._normalize_id(token)
        if txt.startswith("0x"):
            try:
                return int(txt, 16)
            except Exception:
                return default
        try:
            return int(txt, 16)
        except Exception:
            return default

    def _serial_norm(self, serial_value):
        raw = (serial_value or "").strip().lower()
        if not raw:
            return ""
        return re.sub(r"[^a-z0-9]", "", raw)

    @staticmethod
    def _is_placeholder_serial(serial_value):
        normalized = re.sub(r"[^a-z0-9]", "", str(serial_value or "").strip().lower())
        return normalized in {"", "unknown", "12345678"}

    def _clean_detected_serial(self, serial_value):
        serial_text = str(serial_value or "").strip()
        return "" if self._is_placeholder_serial(serial_text) else serial_text

    def _parse_serial_field(self):
        raw = self.serial_var.get().strip()
        parts = [p.strip() for p in raw.split(":") if p.strip()]
        vendor = product = serial_text = ""
        if len(parts) >= 3:
            vendor = self._normalize_id(parts[0])
            product = self._normalize_id(parts[1])
            serial_text = ":".join(parts[2:]).strip()
        elif len(parts) == 1:
            serial_text = parts[0].strip()
        serial_text = self._clean_detected_serial(serial_text)
        if raw.lower() == self.DEFAULT_SERIAL.lower():
            serial_text = ""
        return vendor, product, serial_text

    def _serial_only_value(self):
        _vendor, _product, serial_text = self._parse_serial_field()
        raw = self.serial_var.get().strip()
        if serial_text:
            return serial_text
        if ":" not in raw:
            return raw
        return ""

    def _ft245_serial_spec(self):
        vendor, product, serial_text = self._parse_serial_field()
        vendor = vendor or "0x0403"
        product = product or "0x6001"
        serial_text = serial_text or "12345678"
        return f"{vendor}:{product}:{serial_text}"

    def _infer_port_number(self, devices, selected_device):
        if not devices:
            return 0
        selected_serial = self._clean_detected_serial(selected_device.get("serial", "")).lower()
        valid_serials = []
        for item in devices:
            s = self._clean_detected_serial(item.get("serial", "")).lower()
            if s:
                valid_serials.append(s)
        if selected_serial and selected_serial != "unknown" and valid_serials:
            ordered_serials = sorted(dict.fromkeys(valid_serials))
            if selected_serial in ordered_serials:
                return max(0, min(255, ordered_serials.index(selected_serial)))
        try:
            return max(0, min(255, devices.index(selected_device)))
        except ValueError:
            return 0

    def _enumerate_ftdi_devices(self):
        devices = []
        pyftdi_ok = self._ensure_pyftdi_loaded()
        if not pyftdi_ok:
            self.log("Sainsmart detect: PyFtdi backend unavailable, falling back to USB token scan.")
        if pyftdi_ok:
            Ftdi = self.__class__._Ftdi
            try:
                for desc, ifcount in Ftdi.list_devices("ftdi:///?"):
                    devices.append(
                        {
                            "name": getattr(desc, "description", "") or "FTDI Device",
                            "vendor": f"0x{int(getattr(desc, 'vid', 0x0403)) & 0xFFFF:04x}",
                            "product": f"0x{int(getattr(desc, 'pid', 0x6001)) & 0xFFFF:04x}",
                            "serial": (getattr(desc, "sn", "") or "").strip() or "Unknown",
                            "manufacturer": "FTDI",
                            "path": f"ftdi://{int(getattr(desc, 'vid', 0x0403)) & 0xFFFF:04x}:{int(getattr(desc, 'pid', 0x6001)) & 0xFFFF:04x}:{(getattr(desc, 'sn', '') or '').strip() or 'index'}",
                            "ifcount": int(ifcount),
                        }
                    )
            except Exception as exc:
                self.log(f"PyFtdi device enumeration failed: {exc}")
        if not devices:
            devices = collect_usb_devices_by_tokens(["sainsmart", "ftdi", "0403:6001", "0403", "6001"])
            if not devices:
                for line in lsusb_lines():
                    low = line.lower()
                    if "0403:6001" not in low and "ftdi" not in low and "sainsmart" not in low:
                        continue
                    match = re.search(r"id\s+([0-9a-f]{4}):([0-9a-f]{4})\s*(.*)$", line, re.IGNORECASE)
                    if not match:
                        continue
                    devices.append(
                        {
                            "name": (match.group(3) or "").strip() or "FTDI Device",
                            "vendor": f"0x{match.group(1).lower()}",
                            "product": f"0x{match.group(2).lower()}",
                            "serial": "Unknown",
                            "manufacturer": "Unknown",
                            "path": line.strip(),
                        }
                    )
        deduped = []
        seen = set()
        for dev in devices:
            key = (
                self._normalize_id(dev.get("vendor", "")),
                self._normalize_id(dev.get("product", "")),
                self._serial_norm(dev.get("serial", "")) or str(dev.get("path", "")),
            )
            if key in seen:
                continue
            seen.add(key)
            deduped.append(dev)
        return deduped

    def _device_label(self, dev):
        return f"{dev.get('name', 'FTDI')} [{self._normalize_id(dev.get('vendor', ''))}:{self._normalize_id(dev.get('product', ''))}] SN={(dev.get('serial', '') or 'Unknown')}"

    def _selected_device(self):
        idx = self.device_combo.current()
        if 0 <= idx < len(self.detected_devices):
            return self.detected_devices[idx]
        label = self.device_var.get().strip()
        for dev in self.detected_devices:
            if self._device_label(dev) == label:
                return dev
        return self.detected_devices[0] if self.detected_devices else None

    def _on_device_selected(self):
        selected = self._selected_device()
        if not selected:
            return
        vendor = self._normalize_id(selected.get("vendor", "")) or "0x0403"
        product = self._normalize_id(selected.get("product", "")) or "0x6001"
        serial_text = self._clean_detected_serial(selected.get("serial", "")) or "Unknown"
        self.serial_var.set(f"{vendor}:{product}:{serial_text}")
        self.id_var.set(str(self._infer_port_number(self.detected_devices, selected)))

    def refresh(self):
        devices = self._enumerate_ftdi_devices()
        self.detected_devices = devices
        labels = [self._device_label(dev) for dev in devices]
        self.device_combo["values"] = labels
        self.info.delete("1.0", "end")
        if labels:
            self.device_combo.current(0)
            self.device_var.set(labels[0])
            self._on_device_selected()
            selected = self._selected_device()
            detected_id = self._infer_port_number(devices, selected)
            self._set_detect_status(True, f"{self.serial_var.get()} (Id {detected_id})")
            lines = []
            for idx, dev in enumerate(devices, 1):
                lines.append(
                    f"[{idx}] {self._device_label(dev)}\n"
                    f"  Path: {dev.get('path', 'Unknown')}\n"
                    f"  Port Number (Id): {self._infer_port_number(devices, dev)}"
                )
            self.info.insert("1.0", "\n\n".join(lines))
            self.log(f"Sainsmart USB detected: SerialNumber={self.serial_var.get()} | Port Number (Id)={detected_id}")
        else:
            self.device_var.set("")
            self._set_detect_status(False)
            self.info.insert("1.0", "No FTDI/Sainsmart USB device detected.\n\nDetection tries:\n- PyFtdi device enumeration\n- lsusb scan for FTDI / 0403:6001")
            self.log("No FTDI/Sainsmart USB device detected for serial auto-fill.")
        self._apply_default_output_names_if_empty()

    def _select_device_for_test(self, devices):
        expected_vendor, expected_product, expected_serial = self._parse_serial_field()
        expected_serial_norm = self._serial_norm(expected_serial)
        for dev in devices:
            vendor = self._normalize_id(dev.get("vendor", ""))
            product = self._normalize_id(dev.get("product", ""))
            serial_text = (dev.get("serial", "") or "").strip()
            serial_norm = self._serial_norm(serial_text)
            if expected_serial_norm and serial_norm == expected_serial_norm:
                if (not expected_vendor or vendor == expected_vendor) and (not expected_product or product == expected_product):
                    return dev
        return devices[0] if devices else None

    def _to_pyftdi_id_token(self, token: str):
        txt = self._normalize_id(token)
        return txt[2:] if txt.startswith("0x") else txt

    def _enumerate_pyftdi_urls(self, expected_vendor_hex: str, expected_product_hex: str):
        urls = []
        if not self._ensure_pyftdi_loaded():
            return urls
        Ftdi = self.__class__._Ftdi
        try:
            devs = Ftdi.list_devices("ftdi:///?")
        except Exception as exc:
            self.log(f"PyFtdi device enumeration failed: {exc}")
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
            serial_text = (desc.sn or "").strip()
            for iface in range(1, int(ifcount) + 1):
                if serial_text:
                    urls.append(f"ftdi://{vid_hex}:{pid_hex}:{serial_text}/{iface}")
                urls.append(f"ftdi://{vid_hex}:{pid_hex}:{idx}/{iface}")
                urls.append(f"ftdi://{vid_hex}:{pid_hex}/{iface}")
        seen = set()
        out = []
        for item in urls:
            if item not in seen:
                seen.add(item)
                out.append(item)
        return out

    def _make_pyftdi_url_options(self, dev):
        expected_vendor, expected_product, expected_serial = self._parse_serial_field()
        vendor = expected_vendor or self._normalize_id(dev.get("vendor", "")) or "0x0403"
        product = expected_product or self._normalize_id(dev.get("product", "")) or "0x6001"
        detected_serial = (dev.get("serial", "") or "").strip()
        detected_serial = self._clean_detected_serial(detected_serial)
        pv = self._to_pyftdi_id_token(vendor) or "0403"
        pp = self._to_pyftdi_id_token(product) or "6001"
        urls = []
        if expected_serial:
            urls.append(f"ftdi://{pv}:{pp}:{expected_serial}/1")
        if detected_serial and self._serial_norm(detected_serial) != self._serial_norm(expected_serial):
            urls.append(f"ftdi://{pv}:{pp}:{detected_serial}/1")
        expected_id = self._infer_port_number(self.detected_devices, dev)
        urls.append(f"ftdi://{pv}:{pp}:{expected_id}/1")
        urls.extend(self._enumerate_pyftdi_urls(pv, pp))
        urls.append(f"ftdi://{pv}:{pp}/1")
        seen = set()
        unique = []
        for url in urls:
            if url not in seen:
                seen.add(url)
                unique.append(url)
        return unique

    def _test_output_port(self, output_port: int):
        port = max(1, min(8, int(output_port)))
        devices = self._enumerate_ftdi_devices()
        if not devices:
            msg = "No FTDI/Sainsmart USB devices detected."
            self.log(msg)
            messagebox.showwarning("Sainsmart Output Test", msg)
            return
        if not self._ensure_pyftdi_loaded():
            msg = "FTDI output backend missing (pyftdi)."
            self.log(msg)
            messagebox.showwarning("Sainsmart Output Test", msg)
            return
        selected = self._select_device_for_test(devices)
        if not selected:
            msg = "No Sainsmart/FTDI device available to test."
            self.log(msg)
            messagebox.showwarning("Sainsmart Output Test", msg)
            return
        Ftdi = self.__class__._Ftdi
        GpioAsyncController = self.__class__._GpioAsyncController
        bit = port - 1
        mask = 1 << bit
        active_low = bool(self.active_low_var.get())
        try:
            pulse_ms = max(20, min(5000, int(str(self.pulse_ms_var.get()).strip() or "150")))
        except Exception:
            pulse_ms = 150
        direction_mask = mask
        idle_value = mask if active_low else 0x00
        active_value = 0x00 if active_low else mask
        expected_vendor, expected_product, expected_serial = self._parse_serial_field()
        vendor_token = expected_vendor or self._normalize_id(selected.get("vendor", "")) or "0x0403"
        product_token = expected_product or self._normalize_id(selected.get("product", "")) or "0x6001"
        vid = self._usb_id_to_int(vendor_token, 0x0403)
        pid = self._usb_id_to_int(product_token, 0x6001)
        inferred_id = self._infer_port_number(devices, selected)
        urls = self._make_pyftdi_url_options(selected)
        detected_serial = (selected.get("serial", "") or "").strip()
        detected_serial = self._clean_detected_serial(detected_serial)
        direct_serial_candidates = []
        for s in (expected_serial, detected_serial):
            sn = (s or "").strip()
            if sn and sn not in direct_serial_candidates:
                direct_serial_candidates.append(sn)
        if Ftdi is not None:
            try:
                for desc, _ifcount in Ftdi.find_all([(vid, pid)], nocache=True):
                    sn = (desc.sn or "").strip()
                    if sn and sn not in direct_serial_candidates:
                        direct_serial_candidates.append(sn)
            except Exception as exc:
                self.log(f"PyFtdi direct enumerate failed: {exc}")
        direct_index_candidates = []
        for idx in (int(str(self.id_var.get()).strip() or "0"), int(inferred_id), 0):
            if idx not in direct_index_candidates and 0 <= idx <= 255:
                direct_index_candidates.append(idx)

        self.log(
            f"Testing Sainsmart output port {port} pulse={pulse_ms}ms (active_low={'yes' if active_low else 'no'}) | "
            + f"direction_mask=0x{direction_mask:02x} serials={direct_serial_candidates or ['(none)']} indices={direct_index_candidates}"
        )

        def send_burst(write_fn, pre_pulse_fn=None, release_fn=None):
            if release_fn is not None:
                release_fn()
            else:
                write_fn(idle_value)
            if pre_pulse_fn is not None:
                pre_pulse_fn()
            # Some FTDI relay boards need a short settle after entering bitbang mode
            # before the first state change will latch reliably.
            write_fn(idle_value)
            time.sleep(0.05)
            write_fn(active_value)
            time.sleep(pulse_ms / 1000.0)
            write_fn(idle_value)
            time.sleep(0.02)
            if release_fn is not None:
                release_fn()

        def task():
            last_error = None
            for serial_text in direct_serial_candidates:
                ftdi = None
                try:
                    ftdi = Ftdi()
                    ftdi.open_bitbang(vid, pid, serial=serial_text, interface=1, direction=direction_mask, baudrate=1000, sync=False)
                    send_burst(
                        lambda v: ftdi.write_data(bytes([v])),
                        pre_pulse_fn=lambda: ftdi.set_bitmode(direction_mask, Ftdi.BitMode.BITBANG),
                        release_fn=lambda: ftdi.set_bitmode(0, Ftdi.BitMode.RESET),
                    )
                    self.log(f"PASS: Port {port} burst sent. (direct serial={serial_text})")
                    return
                except Exception as exc:
                    last_error = exc
                    self.log(f"FTDI direct serial failed: {serial_text} | {exc}")
                finally:
                    if ftdi is not None:
                        with contextlib.suppress(Exception):
                            ftdi.write_data(bytes([idle_value]))
                        with contextlib.suppress(Exception):
                            ftdi.close()
            for idx in direct_index_candidates:
                ftdi = None
                try:
                    ftdi = Ftdi()
                    ftdi.open_bitbang(vid, pid, index=idx, interface=1, direction=direction_mask, baudrate=1000, sync=False)
                    send_burst(
                        lambda v: ftdi.write_data(bytes([v])),
                        pre_pulse_fn=lambda: ftdi.set_bitmode(direction_mask, Ftdi.BitMode.BITBANG),
                        release_fn=lambda: ftdi.set_bitmode(0, Ftdi.BitMode.RESET),
                    )
                    self.log(f"PASS: Port {port} burst sent. (direct index={idx})")
                    return
                except Exception as exc:
                    last_error = exc
                    self.log(f"FTDI direct index failed: {idx} | {exc}")
                finally:
                    if ftdi is not None:
                        with contextlib.suppress(Exception):
                            ftdi.write_data(bytes([idle_value]))
                        with contextlib.suppress(Exception):
                            ftdi.close()
            for url in urls:
                gpio = None
                try:
                    gpio = GpioAsyncController()
                    gpio.configure(url, direction=direction_mask, initial=idle_value, frequency=1000)
                    send_burst(
                        gpio.write,
                        pre_pulse_fn=lambda: gpio.ftdi.set_bitmode(direction_mask, Ftdi.BitMode.BITBANG),
                        release_fn=lambda: gpio.ftdi.set_bitmode(0, Ftdi.BitMode.RESET),
                    )
                    self.log(f"PASS: Port {port} burst sent. (url fallback)")
                    return
                except Exception as exc:
                    last_error = exc
                    self.log(f"FTDI URL failed: {url} | {exc}")
                finally:
                    if gpio is not None:
                        with contextlib.suppress(Exception):
                            gpio.close()
            raise RuntimeError(str(last_error) if last_error else f"Could not pulse port {port}.")

        self.app.run_async(task, on_error_message=f"Sainsmart output test failed on port {port}")

    def _ensure_output_popup(self):
        if self.output_popup is not None and self.output_popup.winfo_exists():
            return self.output_popup
        dlg = tk.Toplevel(self)
        dlg.title("Sainsmart Output Tester")
        dlg.geometry("760x420")
        dlg.transient(self.winfo_toplevel())

        outer = ttk.Frame(dlg, padding=10)
        outer.pack(fill="both", expand=True)
        ttk.Label(
            outer,
            text="Pulse the 8 Sainsmart outputs on the selected FTDI controller.",
            justify="left",
        ).pack(anchor="w")

        inner = ttk.Frame(outer)
        inner.pack(fill="both", expand=True, pady=(12, 0))
        self.output_popup_inner = inner

        btn_row = ttk.Frame(outer)
        btn_row.pack(fill="x", pady=(10, 0))
        ttk.Button(btn_row, text="Close", command=dlg.withdraw).pack(side="right")

        self.output_popup = dlg
        return dlg

    def _refresh_output_popup(self):
        if self.output_popup_inner is None:
            return
        for child in self.output_popup_inner.winfo_children():
            child.destroy()
        for idx in range(8):
            btn = ttk.Button(
                self.output_popup_inner,
                text=f"Port {idx + 1}",
                command=lambda n=idx + 1: self._test_output_port(n),
            )
            btn.grid(row=idx // 4, column=idx % 4, padx=6, pady=6, sticky="ew")
        for col in range(4):
            self.output_popup_inner.grid_columnconfigure(col, weight=1)

    def _show_output_popup(self):
        dlg = self._ensure_output_popup()
        self._refresh_output_popup()
        dlg.deiconify()
        dlg.lift()
        with contextlib.suppress(Exception):
            dlg.focus_force()

    def _current_state(self):
        controller_name = self.controller_name_var.get().strip() or "Sainsmart 1"
        channels = self._current_channel_names(controller_name)
        selected = self._selected_device()
        inferred_id = self._infer_port_number(self.detected_devices, selected) if selected else 0
        return {
            "enabled": bool(self.enabled_var.get()),
            "controller_name": controller_name,
            "serial_number": self._ft245_serial_spec(),
            "controller_id": inferred_id,
            "port_number": inferred_id,
            "ledwiz_number": int(str(self.ledwiz_var.get()).strip() or "40"),
            "channel_names": channels,
        }

    def _apply_state(self, data):
        default_name = "Sainsmart 1"
        if not data:
            self.enabled_var.set(False)
            self.controller_name_var.set(default_name)
            self.serial_var.set(self.DEFAULT_SERIAL)
            self.ledwiz_var.set("40")
            channel_names = self._default_channel_names(default_name)
        else:
            self.enabled_var.set(bool(data.get("enabled", False)))
            name = data.get("controller_name", default_name) or default_name
            self.controller_name_var.set(name)
            self.serial_var.set(data.get("serial_number", self.DEFAULT_SERIAL))
            self.ledwiz_var.set(str(int(data.get("ledwiz_number", 40))))
            channel_names = data.get("channel_names") or self._default_channel_names(name)
        defaults = self._default_channel_names(self.controller_name_var.get())
        for idx, var in enumerate(self.output_name_vars):
            value = channel_names[idx] if idx < len(channel_names) and str(channel_names[idx]).strip() else defaults[idx]
            var.set(str(value))

    def _save_state_memory(self):
        self.sainsmart_memory_state = json.loads(json.dumps(self._current_state()))
        self.log(f"Saved Sainsmart state in memory (Port Number: {self.sainsmart_memory_state.get('port_number', 0)}).")

    def _import_current_state(self):
        state = json.loads(json.dumps(self._current_state()))
        state["enabled"] = True
        self.sainsmart_memory_state = json.loads(json.dumps(state))
        self._apply_state(state)
        self.log(f"Imported current Sainsmart settings into state (Port Number: {state.get('port_number', 0)}).")

    def _apply_default_output_names_if_empty(self):
        defaults = self._default_output_names()
        for idx, var in enumerate(self.output_name_vars):
            if not var.get().strip():
                var.set(defaults[idx])

    def _show_text_dialog(self, title: str, text: str):
        dlg = tk.Toplevel(self)
        dlg.title(title)
        dlg.geometry("980x760")
        dlg.transient(self.winfo_toplevel())

        outer = ttk.Frame(dlg, padding=10)
        outer.pack(fill="both", expand=True)

        top = ttk.Frame(outer)
        top.pack(fill="x", pady=(0, 8))
        ttk.Button(top, text="Copy Text", command=lambda: self._copy_to_clipboard(text)).pack(side="left")
        ttk.Button(top, text="Close", command=dlg.destroy).pack(side="right")

        widget = tk.Text(outer, wrap="word")
        widget.pack(fill="both", expand=True)
        widget.insert("1.0", text)
        widget.configure(state="disabled")

    def _build_xml_snippet(self):
        state = self._current_state()
        controller_name = state["controller_name"]
        lines = [
            "<Cabinet>",
            "  <AutoConfigEnabled>false</AutoConfigEnabled>",
            "  <OutputControllers>",
            f'  <FT245RBitbangController Name="{controller_name}">',
            f"    <SerialNumber>{state['serial_number']}</SerialNumber>",
            f"    <Id>{int(state['port_number'])}</Id>",
            "  </FT245RBitbangController>",
            "  </OutputControllers>",
            "  <Toys>",
            "  <LedWizEquivalent>",
            f"    <Name>{controller_name} Equivalent 1</Name>",
            "    <Outputs>",
        ]
        for idx, name in enumerate(state["channel_names"], 1):
            lines.append(
                "      <LedWizEquivalentOutput>"
                + f"<OutputName>{self._sainsmart_output_ref(controller_name, idx)}</OutputName>"
                + f"<LedWizEquivalentOutputNumber>{idx}</LedWizEquivalentOutputNumber>"
                + "</LedWizEquivalentOutput>"
            )
        lines.extend(
            [
                "    </Outputs>",
                f"    <LedWizNumber>{int(state['ledwiz_number'])}</LedWizNumber>",
                "  </LedWizEquivalent>",
                "  </Toys>",
                "</Cabinet>",
            ]
        )
        return "\n".join(lines)

    def _show_xml_log(self):
        text = self._build_xml_snippet()
        self.log("Sainsmart XML snippet generated.")
        self._show_text_dialog("Sainsmart cabinet.xml Snippet", text)

    def _sainsmart_controller_element(self, state):
        elem = ET.Element("FT245RBitbangController", {"Name": state["controller_name"]})
        serial_elem = ET.SubElement(elem, "SerialNumber")
        serial_elem.text = state["serial_number"]
        id_elem = ET.SubElement(elem, "Id")
        id_elem.text = str(int(state["port_number"]))
        return elem

    def _sainsmart_ledwiz_equivalent_element(self, state):
        controller_name = state["controller_name"]
        elem = ET.Element("LedWizEquivalent")
        name_elem = ET.SubElement(elem, "Name")
        name_elem.text = f"{controller_name} Equivalent 1"
        outputs_elem = ET.SubElement(elem, "Outputs")
        for idx, output_name in enumerate(state["channel_names"], 1):
            out = ET.SubElement(outputs_elem, "LedWizEquivalentOutput")
            out_name = ET.SubElement(out, "OutputName")
            out_name.text = self._sainsmart_output_ref(controller_name, idx)
            out_num = ET.SubElement(out, "LedWizEquivalentOutputNumber")
            out_num.text = str(idx)
        lw_elem = ET.SubElement(elem, "LedWizNumber")
        lw_elem.text = str(int(state["ledwiz_number"]))
        return elem

    def _sainsmart_output_ref(self, controller_name: str, idx: int) -> str:
        base = (controller_name or "Sainsmart 1").strip() or "Sainsmart 1"
        return f"{base}.{idx:02d}"

    def _indent_xml(self, root):
        try:
            ET.indent(root, space="  ")
        except Exception:
            pass

    def _prompt_export_conflict(self, controller_name):
        dialog = tk.Toplevel(self)
        dialog.title("Export cabinet.xml")
        dialog.transient(self.winfo_toplevel())
        dialog.grab_set()
        dialog.resizable(False, False)

        result = {"action": "cancel", "name": controller_name}

        body = ttk.Frame(dialog, padding=12)
        body.pack(fill="both", expand=True)

        ttk.Label(
            body,
            text=(
                "A Sainsmart entry with this controller name already exists in cabinet.xml.\n\n"
                "Choose overwrite, or enter a new controller name and export with that name."
            ),
            justify="left",
        ).pack(anchor="w")

        ttk.Label(body, text="Controller Name").pack(anchor="w", pady=(10, 4))
        name_var = tk.StringVar(value=controller_name)
        entry = ttk.Entry(body, textvariable=name_var, width=36)
        entry.pack(fill="x")
        entry.select_range(0, "end")
        entry.focus_set()

        button_row = ttk.Frame(body)
        button_row.pack(fill="x", pady=(12, 0))

        def finish(action):
            result["action"] = action
            result["name"] = name_var.get().strip()
            try:
                dialog.grab_release()
            except Exception:
                pass
            dialog.destroy()

        ttk.Button(button_row, text="Overwrite", command=lambda: finish("overwrite")).pack(side="left")
        ttk.Button(button_row, text="Rename + Export", command=lambda: finish("rename")).pack(side="left", padx=(8, 0))
        ttk.Button(button_row, text="Cancel", command=lambda: finish("cancel")).pack(side="right")

        dialog.protocol("WM_DELETE_WINDOW", lambda: finish("cancel"))
        self.wait_window(dialog)
        return result

    def _prompt_autoconfig_disable(self):
        dialog = tk.Toplevel(self)
        dialog.title("Export cabinet.xml")
        dialog.transient(self.winfo_toplevel())
        dialog.grab_set()
        dialog.resizable(False, False)

        result = {"disable": False}

        body = ttk.Frame(dialog, padding=12)
        body.pack(fill="both", expand=True)

        ttk.Label(
            body,
            text=(
                "cabinet.xml currently has AutoConfigEnabled=true.\n\n"
                "For a manually-defined Sainsmart FT245RBitbangController, this can create a duplicate "
                "auto-configured FTDI controller for the same board.\n\n"
                "Set AutoConfigEnabled to false while exporting?"
            ),
            justify="left",
        ).pack(anchor="w")

        button_row = ttk.Frame(body)
        button_row.pack(fill="x", pady=(12, 0))

        def finish(disable):
            result["disable"] = disable
            try:
                dialog.grab_release()
            except Exception:
                pass
            dialog.destroy()

        ttk.Button(button_row, text="Set False", command=lambda: finish(True)).pack(side="left")
        ttk.Button(button_row, text="Keep True", command=lambda: finish(False)).pack(side="left", padx=(8, 0))
        ttk.Button(button_row, text="Cancel", command=lambda: finish(False)).pack(side="right")

        dialog.protocol("WM_DELETE_WINDOW", lambda: finish(False))
        self.wait_window(dialog)
        return result["disable"]

    def _export_cabinet_xml(self):
        state = self._current_state()
        target = self.CABINET_XML_PATH
        try:
            if target.exists():
                tree = ET.parse(target)
                root = tree.getroot()
            else:
                root = ET.Element("Cabinet")
                tree = ET.ElementTree(root)

            if root.tag != "Cabinet":
                raise RuntimeError(f"Unexpected root element: {root.tag}")

            auto_config_elem = root.find("AutoConfigEnabled")
            if auto_config_elem is None:
                auto_config_elem = ET.Element("AutoConfigEnabled")
                root.insert(0, auto_config_elem)
            auto_config_elem.text = "false"
            self.log("Sainsmart export forced AutoConfigEnabled=false to avoid duplicate FTDI auto-config.")

            output_controllers = root.find("OutputControllers")
            if output_controllers is None:
                output_controllers = ET.SubElement(root, "OutputControllers")

            toys = root.find("Toys")
            if toys is None:
                toys = ET.SubElement(root, "Toys")

            while True:
                controller_name = state["controller_name"]
                ledwiz_name = f"{controller_name} Equivalent 1"

                existing_controller = None
                for child in list(output_controllers):
                    if child.tag == "FT245RBitbangController" and child.attrib.get("Name", "").strip() == controller_name:
                        existing_controller = child
                        break
                existing_ledwiz = None
                for child in list(toys):
                    if child.tag == "LedWizEquivalent":
                        name_elem = child.find("Name")
                        if name_elem is not None and (name_elem.text or "").strip() == ledwiz_name:
                            existing_ledwiz = child
                            break

                if existing_controller is None and existing_ledwiz is None:
                    break

                choice = self._prompt_export_conflict(controller_name)
                if choice["action"] == "cancel":
                    self.log(f"Sainsmart cabinet.xml export cancelled: existing entry matches controller name '{controller_name}'.")
                    return
                if choice["action"] == "overwrite":
                    if existing_controller is not None:
                        output_controllers.remove(existing_controller)
                    if existing_ledwiz is not None:
                        toys.remove(existing_ledwiz)
                    break

                renamed = choice["name"].strip()
                if not renamed:
                    messagebox.showwarning("Export cabinet.xml", "Controller name cannot be empty.")
                    continue
                state["controller_name"] = renamed
                self.controller_name_var.set(renamed)

            new_controller = self._sainsmart_controller_element(state)
            new_ledwiz = self._sainsmart_ledwiz_equivalent_element(state)

            output_controllers.append(new_controller)
            toys.append(new_ledwiz)

            target.parent.mkdir(parents=True, exist_ok=True)
            self._indent_xml(root)
            tree.write(target, encoding="utf-8", xml_declaration=False)
            self.log(f"Sainsmart cabinet.xml export complete: {target}")
            messagebox.showinfo("Export cabinet.xml", f"Sainsmart section exported to:\n\n{target}")
        except Exception as exc:
            self.log(f"Sainsmart cabinet.xml export failed: {exc}")
            messagebox.showwarning("Export cabinet.xml", f"Could not export cabinet.xml.\n\n{exc}")

    def create_udev_rule(self):
        try:
            vendor_token, product_token, serial_text = self._parse_serial_field()
            vendor = self._usb_id_to_int(vendor_token, 0x0403)
            product = self._usb_id_to_int(product_token, 0x6001)
            rule_text = self._build_udev_rule_text("sainsmart", vendor=vendor, product=product, serial_text=serial_text, subsystems=["usb", "tty"])
            self._write_udev_rule_file("sainsmart", rule_text)
        except Exception as exc:
            messagebox.showwarning("Create Udev Rule", f"Failed to create Sainsmart udev rule.\n\n{exc}")


class CabinetConfiguratorTab(BaseTab):
    title = "Cabinet Configurator"
    DEFAULT_CONFIG_DIR = Path.home() / ".local" / "share" / "VPinballX" / "10.8" / "directoutputconfig"
    DOCS_URL = "https://directoutput.github.io/DirectOutput/"
    CONFIG_URL = "https://configtool.vpuniverse.com/"

    def __init__(self, master, app):
        super().__init__(master, app)
        self.controllers = []
        self.led_strips = []
        self.cabinet_xml_filename_hint = "cabinet.xml"
        self.imported_sainsmart_state = None
        self.aled_launcher_popup = None
        self.aled_config_popup = None
        self.aled_test_popup = None
        self.aled_test_controller_combo = None
        self.ctrl_list = None
        self.strip_list = None
        self.ctrl_port_combo = None
        self.strip_output_controller_combo = None
        self.ctrl_preview = None
        self.ctrl_preview_image = None

        top = ttk.Frame(self)
        top.pack(fill="both", expand=True)

        hero = ttk.Frame(top)
        hero.pack(fill="x", anchor="n")

        overview = ttk.LabelFrame(hero, text="Cabinet Configurator Overview", padding=12)
        overview.pack(side="left", fill="both", expand=True)
        ttk.Label(
            overview,
            text=(
                "Build and export cabinet output definitions from the controller settings gathered in the other tabs. "
                "Use this tab to assemble controllers, configure LED strips, and generate cabinet.xml and related files."
            ),
            justify="left",
            wraplength=640,
        ).pack(anchor="w")
        overview_actions = ttk.Frame(overview)
        overview_actions.pack(fill="x", pady=(12, 0))
        ttk.Button(overview_actions, text="Open DOF Docs", command=lambda: self._open_url(self.DOCS_URL)).pack(side="left")
        ttk.Button(overview_actions, text="Open DOF Config Tool", command=lambda: self._open_url(self.CONFIG_URL)).pack(
            side="left", padx=(8, 0)
        )

        action_box = ttk.LabelFrame(hero, text="Cabinet Actions", padding=8)
        action_box.pack_forget()
        action_box.pack(side="left", fill="x", expand=True, anchor="n", padx=(10, 0))
        self.cfg_name_var = tk.StringVar(value="My Cabinet")
        self.cfg_ledwiz_var = tk.StringVar(value="30")
        cabinet_form = ttk.Frame(action_box)
        cabinet_form.pack(fill="x")
        ttk.Label(cabinet_form, text="Cabinet Name").grid(row=0, column=0, sticky="w")
        ttk.Entry(cabinet_form, textvariable=self.cfg_name_var, width=30).grid(row=0, column=1, sticky="w", padx=(8, 18))
        ttk.Label(cabinet_form, text="LedWiz Number").grid(row=0, column=2, sticky="w")
        ttk.Spinbox(cabinet_form, from_=1, to=999, textvariable=self.cfg_ledwiz_var, width=8).grid(row=0, column=3, sticky="w", padx=(8, 0))

        top_btns = ttk.Frame(action_box)
        top_btns.pack(fill="x", pady=(12, 0))
        ttk.Button(top_btns, text="Detect", command=self._open_detect_popup).pack(side="left")
        ttk.Button(top_btns, text="Addressable LED", command=self._open_aled_launcher).pack(side="left")
        ttk.Button(top_btns, text="Generate cabinet file", command=self._save_config).pack(side="left", padx=(8, 0))
        ttk.Button(top_btns, text="Load cabinet file", command=self._load_config).pack(side="left", padx=(8, 0))
        ttk.Button(top_btns, text="Import Sainsmart Settings", command=self._import_sainsmart_state).pack(side="left", padx=(8, 0))
        ttk.Button(top_btns, text="Export GlobalConfig_B2SServer.xml", command=self._save_global_config).pack(side="left", padx=(8, 0))

        note = ttk.Label(
            action_box,
            text="Use Addressable LED to configure strips and run Wemos-style tests. The cabinet.xml preview below updates from the current model.",
            justify="left",
            wraplength=760,
        )
        note.pack(anchor="w", pady=(12, 0))

        preview_box = ttk.LabelFrame(hero, text="Preview", padding=6)
        preview_box.pack(side="right", anchor="n", padx=(10, 0))
        self.cabinet_preview = tk.Canvas(
            preview_box,
            width=280,
            height=170,
            bg="#20252b",
            highlightthickness=1,
            highlightbackground="#4c5562",
        )
        self.cabinet_preview.pack()
        self.cabinet_preview_image = None
        self._load_cabinet_preview()

        # Shared form variables used by the popup editors.
        self.ctrl_name_var = tk.StringVar(value="Wemos 1")
        self.ctrl_type_var = tk.StringVar(value="WemosD1MPStripController")
        self.ctrl_port_var = tk.StringVar(value=default_controller_port())
        self.ctrl_baud_var = tk.StringVar(value="2000000")
        self.ctrl_timeout_var = tk.StringVar(value="300")
        self.ctrl_open_wait_var = tk.StringVar(value="300")
        self.ctrl_hs_start_var = tk.StringVar(value="100")
        self.ctrl_hs_end_var = tk.StringVar(value="100")
        self.ctrl_dtr_var = tk.BooleanVar(value=True)
        self.ctrl_send_len_var = tk.BooleanVar(value=True)
        self.ctrl_compression_var = tk.BooleanVar(value=True)
        self.ctrl_test_on_connect_var = tk.BooleanVar(value=True)
        self.strip_name_var = tk.StringVar(value="Left")
        self.strip_width_var = tk.StringVar(value="1")
        self.strip_height_var = tk.StringVar(value="144")
        self.strip_arrangement_var = tk.StringVar(value="TopDownLeftRight")
        self.strip_color_order_var = tk.StringVar(value="RGB")
        self.strip_first_led_var = tk.StringVar(value="1")
        self.strip_curve_var = tk.StringVar(value="SwissLizardsLedCurve")
        self.strip_brightness_var = tk.StringVar(value="100")
        self.strip_output_controller_var = tk.StringVar()
        self.strip_output_input_var = tk.StringVar(value="1")

        preview_box = ttk.LabelFrame(top, text="cabinet.xml Preview", padding=8)
        preview_box.pack(fill="both", expand=True, pady=(10, 0))
        preview_btns = ttk.Frame(preview_box)
        preview_btns.pack(fill="x", pady=(0, 8))
        ttk.Button(preview_btns, text="View cabinet.xml", command=self._preview_xml_popup).pack(side="left")
        self.summary = tk.Text(preview_box, height=18, wrap="word")
        self.summary.pack(fill="both", expand=True)

        self._refresh_controller_port_options()
        self._refresh_output_controller_names()
        self._generate_summary()

    def _show_text_dialog(self, title: str, text: str):
        dlg = tk.Toplevel(self)
        dlg.title(title)
        dlg.geometry("980x760")
        dlg.transient(self.winfo_toplevel())

        outer = ttk.Frame(dlg, padding=10)
        outer.pack(fill="both", expand=True)

        top = ttk.Frame(outer)
        top.pack(fill="x", pady=(0, 8))
        ttk.Button(top, text="Copy Text", command=lambda: self._copy_to_clipboard(text)).pack(side="left")
        ttk.Button(top, text="Close", command=dlg.destroy).pack(side="right")

        widget = tk.Text(outer, wrap="word")
        widget.pack(fill="both", expand=True)
        widget.insert("1.0", text)
        widget.configure(state="disabled")

    def _load_cabinet_preview(self):
        self.cabinet_preview.delete("all")
        for filename in ("configuration.png", "tab-config.png", "config.png"):
            path = asset_path(filename)
            if path.exists():
                try:
                    image = tk.PhotoImage(file=str(path))
                    self.cabinet_preview_image = image
                    self.cabinet_preview.create_image(140, 85, image=image)
                    return
                except Exception:
                    pass
        self.cabinet_preview.create_text(140, 85, text="Cabinet\nConfigurator", fill="#f0f3f7", font=("TkDefaultFont", 14, "bold"))

    def _open_aled_launcher(self):
        if self.aled_launcher_popup is not None and self.aled_launcher_popup.winfo_exists():
            self.aled_launcher_popup.deiconify()
            self.aled_launcher_popup.lift()
            return
        dlg = tk.Toplevel(self)
        dlg.title("Addressable LED")
        dlg.geometry("440x180")
        dlg.transient(self.winfo_toplevel())
        outer = ttk.Frame(dlg, padding=12)
        outer.pack(fill="both", expand=True)
        ttk.Label(
            outer,
            text="Addressable LED tools",
            font=("TkDefaultFont", 12, "bold"),
        ).pack(anchor="w")
        ttk.Label(
            outer,
            text="Configure strips/controllers or run the same Wemos-style preview tests from a dedicated window.",
            justify="left",
            wraplength=400,
        ).pack(anchor="w", pady=(6, 12))
        row = ttk.Frame(outer)
        row.pack(fill="x")
        ttk.Button(row, text="Configure ALED Strips", command=self._open_aled_config_popup).pack(side="left")
        ttk.Button(row, text="Test", command=self._open_aled_test_popup).pack(side="left", padx=(8, 0))
        ttk.Button(row, text="Close", command=dlg.destroy).pack(side="right")
        self.aled_launcher_popup = dlg

    def _on_aled_config_close(self):
        if self.aled_config_popup is not None and self.aled_config_popup.winfo_exists():
            self.aled_config_popup.destroy()
        self.aled_config_popup = None
        self.ctrl_list = None
        self.strip_list = None
        self.ctrl_port_combo = None
        self.strip_output_controller_combo = None
        self.ctrl_preview = None
        self.ctrl_preview_image = None

    def _open_aled_config_popup(self):
        if self.aled_config_popup is not None and self.aled_config_popup.winfo_exists():
            self.aled_config_popup.deiconify()
            self.aled_config_popup.lift()
            return
        dlg = tk.Toplevel(self)
        dlg.title("Configure ALED Strips")
        dlg.geometry("760x420")
        dlg.minsize(720, 360)
        dlg.transient(self.winfo_toplevel())
        outer = ttk.Frame(dlg, padding=10)
        outer.pack(fill="both", expand=True)
        ttk.Label(
            outer,
            text="Configure the main addressable LED strip definitions used for cabinet.xml generation.",
            justify="left",
            wraplength=700,
        ).pack(anchor="w", pady=(0, 8))

        strips_box = ttk.LabelFrame(outer, text="ALED Strips", padding=8)
        strips_box.pack(fill="x", expand=False)
        self.strip_list = tk.Listbox(strips_box, height=10, exportselection=False)
        self.strip_list.pack(fill="x", expand=False)
        self.strip_list.bind("<<ListboxSelect>>", self._on_strip_select)

        strip_btns = ttk.Frame(strips_box)
        strip_btns.pack(fill="x", pady=(8, 0))
        ttk.Button(strip_btns, text="Add Strip", command=self._prompt_add_strip).pack(side="left")
        ttk.Button(strip_btns, text="Edit Strip", command=self._edit_selected_strip).pack(side="left", padx=(6, 0))
        ttk.Button(strip_btns, text="Remove Strip", command=self._remove_strip).pack(side="left", padx=(6, 0))
        ttk.Button(strip_btns, text="Preview Direction", command=self._preview_selected_strip_direction).pack(side="left", padx=(14, 0))

        close_row = ttk.Frame(outer)
        close_row.pack(fill="x", pady=(10, 0))
        ttk.Button(close_row, text="Close", command=self._on_aled_config_close).pack(side="right")

        dlg.protocol("WM_DELETE_WINDOW", self._on_aled_config_close)
        self.aled_config_popup = dlg
        self._refresh_output_controller_names()
        self._refresh_strip_list()

    def _open_strip_editor(self, title: str, initial: dict | None = None, index: int | None = None):
        dlg = tk.Toplevel(self)
        dlg.title(title)
        dlg.geometry("560x760")
        dlg.minsize(540, 720)
        dlg.transient(self.winfo_toplevel())
        dlg.grab_set()
        outer = ttk.Frame(dlg, padding=12)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="What type of strip?").pack(anchor="w")
        initial = initial or {}
        strip_type_choices = [
            "Right playfield strip",
            "Left playfield strip",
            "Undercab",
            "Speakers",
            "DOT Matrix",
            "Other",
        ]
        initial_name = str(initial.get("name", "") or "").strip()
        strip_type_value = "Right playfield strip"
        for choice in strip_type_choices:
            if initial_name == choice or initial_name.startswith(choice + " "):
                strip_type_value = choice
                break
        strip_type_var = tk.StringVar(value=strip_type_value)
        strip_type_combo = ttk.Combobox(
            outer,
            textvariable=strip_type_var,
            state="readonly",
            values=strip_type_choices,
            width=28,
        )
        strip_type_combo.pack(anchor="w", fill="x", pady=(6, 12))
        ttk.Label(outer, text="Number of LEDs").pack(anchor="w")
        led_count_var = tk.StringVar(value=str(max(1, self._safe_int(initial.get("height", 144), 144))))
        ttk.Entry(outer, textvariable=led_count_var, width=10).pack(anchor="w", pady=(6, 0))
        ttk.Label(outer, text="Width").pack(anchor="w", pady=(12, 0))
        width_var = tk.StringVar(value=str(max(1, self._safe_int(initial.get("width", 1), 1))))
        ttk.Entry(outer, textvariable=width_var, width=10).pack(anchor="w", pady=(6, 0))
        ttk.Label(outer, text="Direction").pack(anchor="w", pady=(12, 0))
        arrangement_var = tk.StringVar(value=initial.get("led_strip_arrangement", default_arrangement_for_strip_type(strip_type_value)))
        ttk.Combobox(
            outer,
            textvariable=arrangement_var,
            state="readonly",
            values=LED_STRIP_ARRANGEMENTS,
            width=30,
        ).pack(anchor="w", fill="x", pady=(6, 0))

        def _on_strip_type_changed(*_args):
            if not initial.get("led_strip_arrangement"):
                arrangement_var.set(default_arrangement_for_strip_type(strip_type_var.get()))

        strip_type_var.trace_add("write", _on_strip_type_changed)
        ttk.Label(outer, text="Color Order").pack(anchor="w", pady=(12, 0))
        color_order_var = tk.StringVar(value=initial.get("color_order", "RGB"))
        ttk.Combobox(
            outer,
            textvariable=color_order_var,
            state="readonly",
            values=["RGB", "GRB", "BRG", "RBG", "BGR", "GBR"],
            width=12,
        ).pack(anchor="w", fill="x", pady=(6, 0))
        ttk.Label(outer, text="Brightness").pack(anchor="w", pady=(12, 0))
        brightness_var = tk.StringVar(value=str(max(0, min(255, self._safe_int(initial.get("brightness", 100), 100)))))
        ttk.Entry(outer, textvariable=brightness_var, width=10).pack(anchor="w", pady=(6, 0))
        ttk.Label(outer, text="Output Controller").pack(anchor="w", pady=(12, 0))
        controller_names = [c.get("name", "Controller") for c in self.controllers]
        output_controller_var = tk.StringVar(value=initial.get("output_controller_name", controller_names[0] if controller_names else ""))
        ttk.Combobox(
            outer,
            textvariable=output_controller_var,
            values=controller_names,
            width=28,
        ).pack(anchor="w", fill="x", pady=(6, 0))
        ttk.Label(outer, text="DOF Port").pack(anchor="w", pady=(12, 0))
        default_output_slot = max(1, min(8, len(self.led_strips) + 1))
        current_output_slot = max(1, min(8, self._safe_int(initial.get("output_input", default_output_slot), default_output_slot)))
        output_input_var = tk.StringVar(value=str(controller_slot_to_dof_port(current_output_slot)))
        ttk.Combobox(
            outer,
            textvariable=output_input_var,
            state="readonly",
            values=[str(controller_slot_to_dof_port(n)) for n, _ in WEMOS_OUTPUT_PIN_MAP],
            width=10,
        ).pack(anchor="w", fill="x", pady=(6, 0))

        def build_strip_data():
            strip_type = strip_type_var.get().strip() or "Other"
            if index is None:
                existing_same = sum(1 for s in self.led_strips if s.get("name", "").startswith(strip_type))
                strip_name = strip_type if existing_same == 0 else f"{strip_type} {existing_same + 1}"
            else:
                strip_name = strip_type
            return {
                "name": strip_name,
                "width": max(1, self._safe_int(width_var.get(), 1)),
                "height": max(1, self._safe_int(led_count_var.get(), 144)),
                "led_strip_arrangement": arrangement_var.get().strip() or "TopDownLeftRight",
                "color_order": color_order_var.get().strip() or "RGB",
                "first_led_number": initial.get("first_led_number", self._next_first_led_number()),
                "fading_curve_name": initial.get("fading_curve_name", "SwissLizardsLedCurve"),
                "brightness": max(0, min(255, self._safe_int(brightness_var.get(), 100))),
                "output_controller_name": output_controller_var.get().strip(),
                "output_input": dof_port_to_controller_slot(self._safe_int(output_input_var.get(), 1)),
            }

        def apply_add():
            data = build_strip_data()
            if index is None:
                data["first_led_number"] = self._next_first_led_number()
                self.led_strips.append(data)
            else:
                data["first_led_number"] = self.led_strips[index].get("first_led_number", 1)
                self.led_strips[index] = data
            self._resequence_strip_first_leds()
            self._refresh_strip_list()
            if self.strip_list is not None and self.strip_list.winfo_exists():
                sel_index = index if index is not None else len(self.led_strips) - 1
                self.strip_list.selection_clear(0, "end")
                self.strip_list.selection_set(sel_index)
            try:
                dlg.grab_release()
            except Exception:
                pass
            dlg.destroy()

        def preview_add():
            self._show_strip_direction_preview(build_strip_data())

        def view_photo():
            self._show_image_dialog("LED Strip Arrangement Value", "ledstrip-arrangement-value.png", parent=dlg)

        row = ttk.Frame(outer)
        row.pack(fill="x", pady=(16, 0))
        ttk.Button(row, text="Save", command=apply_add).pack(side="left")
        ttk.Button(row, text="Preview Direction", command=preview_add).pack(side="left", padx=(8, 0))
        ttk.Button(row, text="View Photo", command=view_photo).pack(side="left", padx=(8, 0))
        ttk.Button(row, text="Cancel", command=dlg.destroy).pack(side="right")

    def _prompt_add_strip(self):
        self._open_strip_editor("Add Strip")

    def _edit_selected_strip(self):
        sel = self.strip_list.curselection() if self.strip_list is not None and self.strip_list.winfo_exists() else ()
        if not sel:
            messagebox.showwarning("Edit Strip", "Select a strip first.")
            return
        index = sel[0]
        self._open_strip_editor("Edit Strip", initial=copy.deepcopy(self.led_strips[index]), index=index)

    def _selected_test_controller(self):
        name = self.aled_test_controller_var.get().strip()
        if not name and self.controllers:
            return self.controllers[0]
        for ctrl in self.controllers:
            if ctrl.get("name", "").strip() == name:
                return ctrl
        return None

    def _detect_aled_test_controller(self):
        ctrl = self._selected_test_controller()
        if ctrl is None:
            imported = self._auto_import_aled_controllers()
            ctrl = self._selected_test_controller()
            if imported:
                self.log("Cabinet ALED detect imported: " + ", ".join(imported))
            if ctrl is None:
                messagebox.showwarning("Addressable LED Test", "No Wemos or Teensy controller could be detected.")
                return
        ctrl_type = str(ctrl.get("type") or "").strip()
        if ctrl_type == "WemosD1MPStripController":
            devices = collect_wemos_usb_devices()
            port_details = collect_serial_port_details()
            matched = []
            seen = set()
            for dev in devices:
                port = match_serial_port_for_device(dev, port_details)
                if port and port not in seen:
                    seen.add(port)
                    matched.append(port)
            chosen = best_serial_port(matched) if matched else ""
        elif ctrl_type == "TeensyStripController":
            devices = collect_usb_devices_by_tokens(["16c0:", "teensy", "pjrc"])
            port_details = collect_serial_port_details()
            matched = []
            seen = set()
            for dev in devices:
                port = match_serial_port_for_device(dev, port_details)
                if port and port not in seen:
                    seen.add(port)
                    matched.append(port)
            chosen = best_serial_port(matched) if matched else ""
        else:
            messagebox.showwarning("Addressable LED Test", f"Unsupported controller type: {ctrl_type or '(none)'}")
            return
        if not chosen:
            messagebox.showwarning("Addressable LED Test", f"No {ctrl_type or 'controller'} serial device detected.")
            return
        ctrl["com_port_name"] = chosen
        self.log(f"Cabinet ALED detect: {ctrl.get('name', 'Controller')} -> {chosen}")
        self._refresh_controller_list()
        if ctrl_type == "WemosD1MPStripController":
            wemos_tab = self._find_wemos_tab()
            if wemos_tab is not None:
                wemos_tab.port_var.set(chosen)
                wemos_tab._set_detect_status(True, chosen)
                wemos_tab._run_detect_flash(chosen)
        elif ctrl_type == "TeensyStripController":
            teensy_tab = self._find_teensy_tab()
            if teensy_tab is not None:
                teensy_tab.port_var.set(chosen)
                teensy_tab._set_detect_status(True, chosen)
                teensy_tab._run_detect_flash(chosen)
        messagebox.showinfo("Addressable LED Test", f"Detected controller port:\n\n{chosen}")

    @staticmethod
    def _word_be(value: int):
        v = int(value) & 0xFFFF
        return bytes([(v >> 8) & 0xFF, v & 0xFF])

    @staticmethod
    def _wait_controller_ack(ser_obj, timeout_s: float = 1.0):
        end = time.time() + max(0.05, float(timeout_s))
        while time.time() < end:
            byte = ser_obj.read(1)
            if not byte:
                continue
            if byte == b"A":
                return
            if byte == b"N":
                raise RuntimeError("controller returned NACK")
        raise RuntimeError("timeout waiting for ACK")

    def _send_cabinet_wemos_cmd(self, ser_obj, payload: bytes, expect_ack: bool = True):
        ser_obj.write(payload)
        ser_obj.flush()
        if expect_ack:
            self._wait_controller_ack(ser_obj)

    def _flash_all_cabinet_wemos_outputs(self, ser_obj, total_outputs: int, strip_len: int, color: bytes):
        self._send_cabinet_wemos_cmd(ser_obj, b"C")
        for output_index in range(total_outputs):
            strip_start = output_index * strip_len
            self._send_cabinet_wemos_cmd(ser_obj, b"F" + self._word_be(strip_start) + self._word_be(strip_len) + color)
        self._send_cabinet_wemos_cmd(ser_obj, b"O")

    def _run_cabinet_led_test(self, mode: str):
        ctrl = self._selected_test_controller()
        if ctrl is None:
            messagebox.showwarning("Addressable LED Test", "Add or select a Wemos controller first.")
            return
        ctrl_type = ctrl.get("type")
        if serial is None:
            messagebox.showwarning("Addressable LED Test", "pyserial is missing in this runtime.")
            return
        port = str(ctrl.get("com_port_name") or "").strip()
        if not port:
            messagebox.showwarning("Addressable LED Test", "Selected controller has no serial port. Click Detect first.")
            return
        baud = self._safe_int(ctrl.get("com_port_baud_rate", 2000000), 2000000)

        def task():
            strip_len = 144
            total_outputs = 8 if ctrl_type == "WemosD1MPStripController" else 6
            brightness = 220
            baud_candidates = []
            for candidate in (2000000, baud, 921600, 460800, 230400, 115200):
                if candidate not in baud_candidates:
                    baud_candidates.append(candidate)
            self.log(f"=== Cabinet ALED {mode.title()} Test ===")
            self.log(f'Controller: {ctrl.get("name", "Wemos")} | Port: {port}')
            last_error = None
            used_baud = None
            for candidate in baud_candidates:
                try:
                    with serial.Serial(port=port, baudrate=candidate, timeout=0.15, write_timeout=0.25) as ser_obj:
                        with contextlib.suppress(Exception):
                            ser_obj.reset_input_buffer()
                            ser_obj.reset_output_buffer()
                        self._send_cabinet_wemos_cmd(ser_obj, b"L" + self._word_be(strip_len))
                        for output_index in range(total_outputs):
                            self._send_cabinet_wemos_cmd(ser_obj, b"Z" + bytes([output_index, 7]) + self._word_be(strip_len))
                            self._send_cabinet_wemos_cmd(ser_obj, b"B" + bytes([output_index, 7, brightness]))
                        if mode == "pulse":
                            for _ in range(5):
                                self._flash_all_cabinet_wemos_outputs(ser_obj, total_outputs, strip_len, bytes([255, 255, 255]))
                                time.sleep(0.2)
                                self._send_cabinet_wemos_cmd(ser_obj, b"C")
                                self._send_cabinet_wemos_cmd(ser_obj, b"O")
                                time.sleep(0.18)
                        elif mode == "chase":
                            for output_index in range(total_outputs):
                                strip_start = output_index * strip_len
                                for local_idx in range(strip_len):
                                    self._send_cabinet_wemos_cmd(ser_obj, b"C")
                                    self._send_cabinet_wemos_cmd(ser_obj, b"F" + self._word_be(strip_start + local_idx) + self._word_be(1) + bytes([255, 0, 0]))
                                    self._send_cabinet_wemos_cmd(ser_obj, b"O")
                            self._send_cabinet_wemos_cmd(ser_obj, b"C")
                            self._send_cabinet_wemos_cmd(ser_obj, b"O")
                        else:
                            end_time = time.time() + 5.0
                            while time.time() < end_time:
                                self._send_cabinet_wemos_cmd(ser_obj, b"C")
                                for output_index in range(total_outputs):
                                    strip_start = output_index * strip_len
                                    segment_len = random.randint(4, min(24, strip_len))
                                    segment_pos = random.randint(0, strip_len - segment_len)
                                    color = bytes([random.randint(0, 255), random.randint(0, 255), random.randint(0, 255)])
                                    self._send_cabinet_wemos_cmd(ser_obj, b"F" + self._word_be(strip_start + segment_pos) + self._word_be(segment_len) + color)
                                self._send_cabinet_wemos_cmd(ser_obj, b"O")
                                time.sleep(0.08)
                            self._send_cabinet_wemos_cmd(ser_obj, b"C")
                            self._send_cabinet_wemos_cmd(ser_obj, b"O")
                    used_baud = candidate
                    break
                except Exception as exc:
                    last_error = exc
                    self.log(f"Cabinet ALED {mode} baud {candidate} failed: {exc}")
            if used_baud is None:
                raise RuntimeError(str(last_error) if last_error else "No controller baud responded.")
            self.log(f"Cabinet ALED {mode} test complete on {port} at {used_baud} baud ({ctrl_type}).")

        self.app.run_async(task, on_error_message=f"Cabinet ALED {mode} test failed")

    def _open_aled_test_popup(self):
        if self.aled_test_popup is not None and self.aled_test_popup.winfo_exists():
            self.aled_test_popup.deiconify()
            self.aled_test_popup.lift()
            return
        dlg = tk.Toplevel(self)
        dlg.title("Addressable LED Test")
        dlg.geometry("520x180")
        dlg.transient(self.winfo_toplevel())
        outer = ttk.Frame(dlg, padding=12)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="Controller").pack(anchor="w")
        self.aled_test_controller_var = tk.StringVar()
        combo = ttk.Combobox(outer, textvariable=self.aled_test_controller_var, state="readonly", width=40)
        combo.pack(anchor="w", fill="x", pady=(6, 12))
        self.aled_test_controller_combo = combo
        controller_names = [c.get("name", "Controller") for c in self.controllers]
        combo["values"] = controller_names
        if controller_names:
            self.aled_test_controller_var.set(controller_names[0])
        row = ttk.Frame(outer)
        row.pack(fill="x")
        ttk.Button(row, text="Detect", command=self._detect_aled_test_controller).pack(side="left")
        ttk.Button(row, text="Chase Test", command=lambda: self._run_cabinet_led_test("chase")).pack(side="left", padx=(8, 0))
        ttk.Button(row, text="Pulse Test", command=lambda: self._run_cabinet_led_test("pulse")).pack(side="left", padx=(8, 0))
        ttk.Button(row, text="Random Preview", command=lambda: self._run_cabinet_led_test("random")).pack(side="left", padx=(8, 0))
        ttk.Button(row, text="Close", command=dlg.destroy).pack(side="right")
        self.aled_test_popup = dlg

    def _refresh_aled_test_controller_options(self):
        if self.aled_test_controller_combo is None or not self.aled_test_controller_combo.winfo_exists():
            return
        controller_names = [c.get("name", "Controller") for c in self.controllers]
        self.aled_test_controller_combo["values"] = controller_names
        current = self.aled_test_controller_var.get().strip()
        if current and current in controller_names:
            self.aled_test_controller_var.set(current)
        elif controller_names:
            self.aled_test_controller_var.set(controller_names[0])
        else:
            self.aled_test_controller_var.set("")

    def _auto_import_aled_controllers(self):
        imported = []

        wemos_tab = self._find_wemos_tab()
        wemos_port = ""
        wemos_baud = 921600
        if wemos_tab is not None:
            wemos_port = wemos_tab.port_var.get().strip()
            wemos_baud = self._safe_int(wemos_tab.baud_var.get(), 921600)
            if not wemos_port:
                devices = collect_wemos_usb_devices()
                port_details = collect_serial_port_details()
                matches = []
                for dev in devices:
                    match = match_serial_port_for_device(dev, port_details)
                    if match and match not in matches:
                        matches.append(match)
                wemos_port = best_serial_port(matches) or ""
                if wemos_port:
                    wemos_tab.port_var.set(wemos_port)
        if wemos_port:
            self._upsert_controller(
                {
                    "name": "Wemos 1",
                    "type": "WemosD1MPStripController",
                    "com_port_name": wemos_port,
                    "com_port_dtr_enable": True,
                    "com_port_timeout_ms": 300,
                    "com_port_baud_rate": wemos_baud,
                    "com_port_open_wait_ms": 300,
                    "com_port_handshake_start_wait_ms": 100,
                    "com_port_handshake_end_wait_ms": 100,
                    "send_per_ledstrip_length": True,
                    "use_compression": True,
                    "test_on_connect": True,
                    "number_of_leds": [0] * 8,
                }
            )
            imported.append("Wemos 1")

        teensy_tab = self._find_teensy_tab()
        teensy_port = ""
        if teensy_tab is not None:
            teensy_port = teensy_tab.port_var.get().strip()
            if not teensy_port:
                devices = collect_usb_devices_by_tokens(["16c0:", "teensy", "pjrc"])
                port_details = collect_serial_port_details()
                matches = []
                for dev in devices:
                    match = match_serial_port_for_device(dev, port_details)
                    if match and match not in matches:
                        matches.append(match)
                teensy_port = best_serial_port(matches) or ""
                if teensy_port:
                    teensy_tab.port_var.set(teensy_port)
        if teensy_port:
            self._upsert_controller(
                {
                    "name": "Teensy 1",
                    "type": "TeensyStripController",
                    "com_port_name": teensy_port,
                    "com_port_dtr_enable": True,
                    "com_port_timeout_ms": 300,
                    "com_port_baud_rate": 2000000,
                    "com_port_open_wait_ms": 300,
                    "com_port_handshake_start_wait_ms": 100,
                    "com_port_handshake_end_wait_ms": 100,
                    "send_per_ledstrip_length": True,
                    "use_compression": True,
                    "test_on_connect": True,
                    "number_of_leds": [0] * 8,
                }
            )
            imported.append("Teensy 1")

        if imported:
            self._refresh_aled_test_controller_options()
        return imported

    def _show_strip_direction_preview(self, strip):
        arrangement = strip.get("led_strip_arrangement", "TopDownLeftRight")
        led_count = 25
        dlg = tk.Toplevel(self)
        dlg.title("Strip Direction Preview")
        dlg.geometry("1120x520")
        dlg.transient(self.winfo_toplevel())
        dlg.grab_set()

        outer = tk.Frame(dlg, bg="#11161b")
        outer.pack(fill="both", expand=True)
        state = {"after_id": None, "closing": False}

        def close_preview():
            if state["closing"]:
                return
            state["closing"] = True
            if state["after_id"] is not None:
                with contextlib.suppress(Exception):
                    dlg.after_cancel(state["after_id"])
                state["after_id"] = None
            with contextlib.suppress(Exception):
                dlg.grab_release()
            with contextlib.suppress(Exception):
                dlg.destroy()

        header = tk.Frame(outer, bg="#11161b")
        header.pack(fill="x", padx=12, pady=12)
        tk.Label(
            header,
            text=f"{strip.get('name', 'LedStrip')}  |  {arrangement}  |  Start LED {strip.get('first_led_number', 1)}",
            bg="#11161b",
            fg="#f1f5f9",
            anchor="w",
        ).pack(side="left")
        tk.Button(
            header,
            text="Close",
            command=close_preview,
            bg="#23303b",
            fg="#f1f5f9",
            activebackground="#2f4252",
            activeforeground="#ffffff",
        ).pack(side="right")

        canvas = tk.Canvas(outer, width=1080, height=360, bg="#0b0f14", highlightthickness=0)
        canvas.pack(fill="both", expand=True, padx=12, pady=(0, 12))

        is_alternating = "Alternate" in arrangement
        size = 7
        items = {}
        order = []
        start_marker = None
        end_marker = None

        def row_lr(row):
            return [(row, c) for c in range(cols)]

        def row_rl(row):
            return [(row, c) for c in range(cols - 1, -1, -1)]

        def col_td(col):
            return [(r, col) for r in range(rows)]

        def col_bu(col):
            return [(r, col) for r in range(rows - 1, -1, -1)]

        def build_order():
            arr = arrangement.strip()
            order = []
            if arr == "LeftRightTopDown":
                for r in range(rows):
                    order.extend(row_lr(r))
            elif arr == "LeftRightBottomUp":
                for r in range(rows - 1, -1, -1):
                    order.extend(row_lr(r))
            elif arr == "RightLeftTopDown":
                for r in range(rows):
                    order.extend(row_rl(r))
            elif arr == "RightLeftBottomUp":
                for r in range(rows - 1, -1, -1):
                    order.extend(row_rl(r))
            elif arr == "TopDownLeftRight":
                for c in range(cols):
                    order.extend(col_td(c))
            elif arr == "TopDownRightLeft":
                for c in range(cols - 1, -1, -1):
                    order.extend(col_td(c))
            elif arr == "BottomUpLeftRight":
                for c in range(cols):
                    order.extend(col_bu(c))
            elif arr == "BottomUpRightLeft":
                for c in range(cols - 1, -1, -1):
                    order.extend(col_bu(c))
            elif arr == "LeftRightAlternateTopDown":
                for r in range(rows):
                    order.extend(row_lr(r) if r % 2 == 0 else row_rl(r))
            elif arr == "LeftRightAlternateBottomUp":
                seq = list(range(rows - 1, -1, -1))
                for idx, r in enumerate(seq):
                    order.extend(row_lr(r) if idx % 2 == 0 else row_rl(r))
            elif arr == "RightLeftAlternateTopDown":
                for r in range(rows):
                    order.extend(row_rl(r) if r % 2 == 0 else row_lr(r))
            elif arr == "RightLeftAlternateBottomUp":
                seq = list(range(rows - 1, -1, -1))
                for idx, r in enumerate(seq):
                    order.extend(row_rl(r) if idx % 2 == 0 else row_lr(r))
            elif arr == "TopDownAlternateLeftRight":
                for c in range(cols):
                    order.extend(col_td(c) if c % 2 == 0 else col_bu(c))
            elif arr == "TopDownAlternateRightLeft":
                seq = list(range(cols - 1, -1, -1))
                for idx, c in enumerate(seq):
                    order.extend(col_td(c) if idx % 2 == 0 else col_bu(c))
            elif arr == "BottomUpAlternateLeftRight":
                for c in range(cols):
                    order.extend(col_bu(c) if c % 2 == 0 else col_td(c))
            elif arr == "BottomUpAlternateRightLeft":
                seq = list(range(cols - 1, -1, -1))
                for idx, c in enumerate(seq):
                    order.extend(col_bu(c) if idx % 2 == 0 else col_td(c))
            else:
                for r in range(rows):
                    order.extend(row_lr(r))
            return order

        if is_alternating:
            rows = 5
            cols = 25
            cell_w = 38
            cell_h = 58
            left = 70
            top = 54
            order = build_order()
            centers = {}
            for r in range(rows):
                for c in range(cols):
                    x = left + c * cell_w
                    y = top + r * cell_h
                    centers[(r, c)] = (x, y)
                    items[(r, c)] = canvas.create_oval(
                        x - size,
                        y - size,
                        x + size,
                        y + size,
                        fill="#243242",
                        outline="#41576d",
                        width=2,
                    )

            points = []
            for cell in order:
                x, y = centers[cell]
                points.extend((x, y))
            canvas.create_line(*points, fill="#53677d", width=5, capstyle="round", joinstyle="round", smooth=False)

            start_marker = items[order[0]] if order else None
            end_marker = items[order[-1]] if order else None
        else:
            if arrangement.startswith("TopDown") or arrangement.startswith("BottomUp"):
                x = 540
                top = 48
                step = 16
                descending = arrangement.startswith("TopDown")
                order = list(range(led_count))
                positions = []
                for idx in range(led_count):
                    y = top + idx * step
                    positions.append((x, y))
                if not descending:
                    positions = list(reversed(positions))
                points = []
                for idx, (px, py) in enumerate(positions):
                    items[idx] = canvas.create_oval(
                        px - size,
                        py - size,
                        px + size,
                        py + size,
                        fill="#243242",
                        outline="#41576d",
                        width=2,
                    )
                    points.extend((px, py))
                canvas.create_line(*points, fill="#53677d", width=5, capstyle="round", joinstyle="round", smooth=False)
            else:
                y = 190
                left = 90
                step = 36
                forward = arrangement.startswith("LeftRight")
                order = list(range(led_count))
                positions = []
                for idx in range(led_count):
                    x = left + idx * step
                    positions.append((x, y))
                if not forward:
                    positions = list(reversed(positions))
                points = []
                for idx, (px, py) in enumerate(positions):
                    items[idx] = canvas.create_oval(
                        px - size,
                        py - size,
                        px + size,
                        py + size,
                        fill="#243242",
                        outline="#41576d",
                        width=2,
                    )
                    points.extend((px, py))
                canvas.create_line(*points, fill="#53677d", width=5, capstyle="round", joinstyle="round", smooth=False)

            start_marker = items[order[0]] if order else None
            end_marker = items[order[-1]] if order else None

        if start_marker is not None:
            x1, y1, x2, y2 = canvas.coords(start_marker)
            canvas.create_oval(x1 - 4, y1 - 4, x2 + 4, y2 + 4, outline="#ff3ea5", width=3)
        if end_marker is not None:
            x1, y1, x2, y2 = canvas.coords(end_marker)
            canvas.create_oval(x1 - 2, y1 - 2, x2 + 2, y2 + 2, fill="#f59e0b", outline="#fbbf24", width=2)

        def animate(index=0):
            if state["closing"] or not dlg.winfo_exists():
                return
            for cell, item in items.items():
                canvas.itemconfigure(item, fill="#243242", outline="#41576d")
            if start_marker is not None:
                canvas.itemconfigure(start_marker, outline="#ff3ea5")
            if end_marker is not None:
                canvas.itemconfigure(end_marker, fill="#f59e0b", outline="#fbbf24")
            if order:
                current = items[order[index % len(order)]]
                canvas.itemconfigure(current, fill="#00d084", outline="#b9ffd9")
                state["after_id"] = dlg.after(90, lambda: animate(index + 1))

        dlg.protocol("WM_DELETE_WINDOW", close_preview)
        animate()

    def _preview_selected_strip_direction(self):
        if self.strip_list is None:
            return
        sel = self.strip_list.curselection()
        if not sel:
            messagebox.showinfo("Preview Direction", "Select a strip in the list first.")
            return
        strip = self.led_strips[sel[0]]
        self._show_strip_direction_preview(strip)

    def refresh(self):
        self._refresh_controller_port_options()

    def _safe_int(self, value, default=0):
        try:
            return int(str(value).strip())
        except Exception:
            return default

    def _text_to_bool(self, value, default=False):
        txt = str(value or "").strip().lower()
        if txt in ("1", "true", "yes", "on"):
            return True
        if txt in ("0", "false", "no", "off"):
            return False
        return default

    def _write_xml_value(self, parent, tag, value):
        child = ET.SubElement(parent, tag)
        child.text = str(value)
        return child

    def _xml_to_string(self, root):
        clone = copy.deepcopy(root)
        tree = ET.ElementTree(clone)
        ET.indent(tree, space="  ")
        return "<?xml version=\"1.0\"?>\n" + ET.tostring(clone, encoding="unicode") + "\n"

    def _refresh_controller_port_options(self):
        ports = serial_ports() or [default_controller_port()]
        if self.ctrl_port_combo is not None and self.ctrl_port_combo.winfo_exists():
            self.ctrl_port_combo["values"] = ports
        if not self.ctrl_port_var.get().strip():
            self.ctrl_port_var.set(default_controller_port())

    def _detect_controller_port(self):
        self._refresh_controller_port_options()
        detected = best_serial_port(serial_ports()) or default_controller_port()
        self.ctrl_port_var.set(detected)
        self.log(f"Cabinet configurator controller detect: {detected}")

    def _controller_form_data(self):
        return {
            "name": self.ctrl_name_var.get().strip() or "Controller",
            "type": self.ctrl_type_var.get().strip() or "WemosD1MPStripController",
            "com_port_name": self.ctrl_port_var.get().strip() or default_controller_port(),
            "com_port_dtr_enable": bool(self.ctrl_dtr_var.get()),
            "com_port_timeout_ms": self._safe_int(self.ctrl_timeout_var.get(), 300),
            "com_port_baud_rate": self._safe_int(self.ctrl_baud_var.get(), 2000000),
            "com_port_open_wait_ms": self._safe_int(self.ctrl_open_wait_var.get(), 300),
            "com_port_handshake_start_wait_ms": self._safe_int(self.ctrl_hs_start_var.get(), 100),
            "com_port_handshake_end_wait_ms": self._safe_int(self.ctrl_hs_end_var.get(), 100),
            "send_per_ledstrip_length": bool(self.ctrl_send_len_var.get()),
            "use_compression": bool(self.ctrl_compression_var.get()),
            "test_on_connect": bool(self.ctrl_test_on_connect_var.get()),
            "number_of_leds": [0] * 8,
        }

    def _strip_form_data(self):
        output_input = self._safe_int(self.strip_output_input_var.get(), 1)
        if output_input < 1:
            output_input = 1
        return {
            "name": self.strip_name_var.get().strip() or "LedStrip",
            "width": max(1, self._safe_int(self.strip_width_var.get(), 1)),
            "height": max(1, self._safe_int(self.strip_height_var.get(), 144)),
            "led_strip_arrangement": self.strip_arrangement_var.get().strip() or "TopDownLeftRight",
            "color_order": self.strip_color_order_var.get().strip() or "RGB",
            "first_led_number": max(1, self._safe_int(self.strip_first_led_var.get(), 1)),
            "fading_curve_name": self.strip_curve_var.get().strip() or "SwissLizardsLedCurve",
            "brightness": max(0, min(255, self._safe_int(self.strip_brightness_var.get(), 100))),
            "output_controller_name": self.strip_output_controller_var.get().strip(),
            "output_input": output_input,
        }

    def _on_controller_select(self, _event=None):
        if self.ctrl_list is None or not self.ctrl_list.winfo_exists():
            return
        sel = self.ctrl_list.curselection()
        if not sel:
            return
        c = self.controllers[sel[0]]
        self.ctrl_name_var.set(c.get("name", "Controller"))
        self.ctrl_type_var.set(c.get("type", "WemosD1MPStripController"))
        self.ctrl_port_var.set(c.get("com_port_name", default_controller_port()))
        self.ctrl_baud_var.set(str(c.get("com_port_baud_rate", 2000000)))
        self.ctrl_timeout_var.set(str(c.get("com_port_timeout_ms", 300)))
        self.ctrl_open_wait_var.set(str(c.get("com_port_open_wait_ms", 300)))
        self.ctrl_hs_start_var.set(str(c.get("com_port_handshake_start_wait_ms", 100)))
        self.ctrl_hs_end_var.set(str(c.get("com_port_handshake_end_wait_ms", 100)))
        self.ctrl_dtr_var.set(bool(c.get("com_port_dtr_enable", True)))
        self.ctrl_send_len_var.set(bool(c.get("send_per_ledstrip_length", True)))
        self.ctrl_compression_var.set(bool(c.get("use_compression", False)))
        self.ctrl_test_on_connect_var.set(bool(c.get("test_on_connect", False)))
        self._update_controller_preview()

    def _refresh_controller_list(self):
        if self.ctrl_list is not None and self.ctrl_list.winfo_exists():
            self.ctrl_list.delete(0, "end")
            for c in self.controllers:
                self.ctrl_list.insert("end", f"{c.get('name', 'Controller')} ({c.get('type', 'Unknown')})")
        self._refresh_output_controller_names()
        self._generate_summary()

    def _add_controller(self):
        self.controllers.append(self._controller_form_data())
        self._refresh_controller_list()

    def _update_controller(self):
        sel = self.ctrl_list.curselection() if self.ctrl_list is not None and self.ctrl_list.winfo_exists() else ()
        if not sel:
            self._add_controller()
            return
        self.controllers[sel[0]] = self._controller_form_data()
        self._refresh_controller_list()
        self.ctrl_list.selection_set(sel[0])

    def _remove_controller(self):
        sel = self.ctrl_list.curselection() if self.ctrl_list is not None and self.ctrl_list.winfo_exists() else ()
        if not sel:
            return
        del self.controllers[sel[0]]
        self._refresh_controller_list()

    def _on_strip_select(self, _event=None):
        if self.strip_list is None or not self.strip_list.winfo_exists():
            return
        sel = self.strip_list.curselection()
        if not sel:
            return
        s = self.led_strips[sel[0]]
        self.strip_name_var.set(s.get("name", "LedStrip"))
        self.strip_width_var.set(str(s.get("width", 1)))
        self.strip_height_var.set(str(s.get("height", 144)))
        self.strip_arrangement_var.set(s.get("led_strip_arrangement", "TopDownLeftRight"))
        self.strip_color_order_var.set(s.get("color_order", "RGB"))
        self.strip_first_led_var.set(str(s.get("first_led_number", 1)))
        self.strip_curve_var.set(s.get("fading_curve_name", "SwissLizardsLedCurve"))
        self.strip_brightness_var.set(str(s.get("brightness", 100)))
        self.strip_output_controller_var.set(s.get("output_controller_name", ""))
        self.strip_output_input_var.set(str(s.get("output_input", 1)))

    def _refresh_strip_list(self):
        if self.strip_list is not None and self.strip_list.winfo_exists():
            self.strip_list.delete(0, "end")
            for s in self.led_strips:
                self.strip_list.insert("end", s.get("name", "LedStrip"))
        self._generate_summary()

    def _resequence_strip_first_leds(self):
        first_led = 1
        for strip in self.led_strips:
            strip["first_led_number"] = first_led
            first_led += max(1, int(strip.get("width", 1))) * max(1, int(strip.get("height", 1)))

    def _next_first_led_number(self):
        if not self.led_strips:
            return 1
        last = self.led_strips[-1]
        return int(last.get("first_led_number", 1)) + max(1, int(last.get("width", 1))) * max(1, int(last.get("height", 1)))

    def _add_strip(self):
        data = self._strip_form_data()
        data["first_led_number"] = self._next_first_led_number()
        self.led_strips.append(data)
        self._resequence_strip_first_leds()
        self._refresh_strip_list()

    def _update_strip(self):
        self._edit_selected_strip()

    def _remove_strip(self):
        sel = self.strip_list.curselection() if self.strip_list is not None and self.strip_list.winfo_exists() else ()
        if not sel:
            return
        del self.led_strips[sel[0]]
        self._resequence_strip_first_leds()
        self._refresh_strip_list()

    def _refresh_output_controller_names(self):
        names = [c.get("name", "Controller") for c in self.controllers]
        if self.strip_output_controller_combo is not None and self.strip_output_controller_combo.winfo_exists():
            self.strip_output_controller_combo["values"] = names
        if not self.strip_output_controller_var.get().strip() and names:
            self.strip_output_controller_var.set(names[0])

    def _update_controller_preview(self):
        if self.ctrl_preview is None or not self.ctrl_preview.winfo_exists():
            return
        ctrl_type = self.ctrl_type_var.get().strip()
        self.ctrl_preview.delete("all")
        filename = "WemosD1Mini.jpg" if ctrl_type == "WemosD1MPStripController" else "Teensy.jpg"
        for candidate in (filename, filename.lower(), filename.replace(".jpg", ".png"), filename.lower().replace(".jpg", ".png")):
            path = asset_path(candidate)
            if path.exists():
                try:
                    image = tk.PhotoImage(file=str(path))
                    self.ctrl_preview_image = image
                    self.ctrl_preview.create_image(90, 55, image=image)
                    return
                except Exception:
                    pass
        self.ctrl_preview.create_text(90, 55, text=ctrl_type or "Controller", fill="#f0f3f7")

    def _find_sainsmart_tab(self):
        for tab in self.app.tabs:
            if isinstance(tab, SainsmartTab):
                return tab
        return None

    def _find_wemos_tab(self):
        for tab in self.app.tabs:
            if isinstance(tab, WemosTab):
                return tab
        return None

    def _find_teensy_tab(self):
        for tab in self.app.tabs:
            if isinstance(tab, TeensyTab):
                return tab
        return None

    def _open_detect_popup(self):
        dlg = tk.Toplevel(self)
        dlg.title("Detect Devices")
        dlg.geometry("430x250")
        dlg.transient(self.winfo_toplevel())
        dlg.grab_set()
        outer = ttk.Frame(dlg, padding=12)
        outer.pack(fill="both", expand=True)
        ttk.Label(
            outer,
            text="Please select all USB devices you want to use in the cabinet.xml.",
            justify="left",
            wraplength=390,
        ).pack(anchor="w")
        wemos_var = tk.BooleanVar(value=True)
        teensy_var = tk.BooleanVar(value=False)
        sainsmart_var = tk.BooleanVar(value=True)
        aled_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(outer, text="Wemos", variable=wemos_var).pack(anchor="w", pady=(10, 0))
        ttk.Checkbutton(outer, text="Teensy", variable=teensy_var).pack(anchor="w")
        ttk.Checkbutton(outer, text="Sainsmart", variable=sainsmart_var).pack(anchor="w")
        ttk.Checkbutton(outer, text="Addressable LED", variable=aled_var).pack(anchor="w")

        def apply_detect():
            self._detect_selected_devices(
                include_wemos=bool(wemos_var.get()),
                include_teensy=bool(teensy_var.get()),
                include_sainsmart=bool(sainsmart_var.get()),
                include_aled=bool(aled_var.get()),
            )
            try:
                dlg.grab_release()
            except Exception:
                pass
            dlg.destroy()

        row = ttk.Frame(outer)
        row.pack(fill="x", pady=(16, 0))
        ttk.Button(row, text="Apply", command=apply_detect).pack(side="left")
        ttk.Button(row, text="Cancel", command=dlg.destroy).pack(side="right")

    def _upsert_controller(self, controller):
        name = controller.get("name", "").strip()
        for idx, existing in enumerate(self.controllers):
            if existing.get("name", "").strip() == name:
                self.controllers[idx] = controller
                self._refresh_controller_list()
                return
        self.controllers.append(controller)
        self._refresh_controller_list()

    def _remove_controllers_by_type(self, controller_types):
        types = set(controller_types)
        removed_names = [c.get("name", "").strip() for c in self.controllers if c.get("type") in types]
        if removed_names:
            self.controllers = [c for c in self.controllers if c.get("type") not in types]
        return [name for name in removed_names if name]

    def _remove_controller_by_name_and_type(self, name: str, controller_type: str):
        before = len(self.controllers)
        self.controllers = [
            c for c in self.controllers
            if not (
                c.get("name", "").strip() == name
                and c.get("type", "").strip() == controller_type
            )
        ]
        return before != len(self.controllers)

    def _sync_saved_controller_state(self):
        wemos_tab = self._find_wemos_tab()
        if wemos_tab is not None and bool(wemos_tab.save_state_var.get()):
            port = wemos_tab.port_var.get().strip()
            baud = self._safe_int(wemos_tab.baud_var.get(), 921600)
            if not port:
                devices = collect_wemos_usb_devices()
                port_details = collect_serial_port_details()
                matches = []
                for dev in devices:
                    match = match_serial_port_for_device(dev, port_details)
                    if match and match not in matches:
                        matches.append(match)
                port = best_serial_port(matches) or ""
                if port:
                    wemos_tab.port_var.set(port)
            if port:
                self._upsert_controller(
                    {
                        "name": "Wemos 1",
                        "type": "WemosD1MPStripController",
                        "com_port_name": port,
                        "com_port_dtr_enable": True,
                        "com_port_timeout_ms": 300,
                        "com_port_baud_rate": baud,
                        "com_port_open_wait_ms": 300,
                        "com_port_handshake_start_wait_ms": 100,
                        "com_port_handshake_end_wait_ms": 100,
                        "send_per_ledstrip_length": True,
                        "use_compression": True,
                        "test_on_connect": True,
                        "number_of_leds": [0] * 8,
                    }
                )
        else:
            self._remove_controller_by_name_and_type("Wemos 1", "WemosD1MPStripController")

        teensy_tab = self._find_teensy_tab()
        if teensy_tab is not None and bool(teensy_tab.save_state_var.get()):
            port = teensy_tab.port_var.get().strip()
            if not port:
                devices = collect_usb_devices_by_tokens(["16c0:", "teensy", "pjrc"])
                port_details = collect_serial_port_details()
                matches = []
                for dev in devices:
                    match = match_serial_port_for_device(dev, port_details)
                    if match and match not in matches:
                        matches.append(match)
                port = best_serial_port(matches) or ""
                if port:
                    teensy_tab.port_var.set(port)
            if port:
                self._upsert_controller(
                    {
                        "name": "Teensy 1",
                        "type": "TeensyStripController",
                        "com_port_name": port,
                        "com_port_dtr_enable": True,
                        "com_port_timeout_ms": 300,
                        "com_port_baud_rate": 2000000,
                        "com_port_open_wait_ms": 300,
                        "com_port_handshake_start_wait_ms": 100,
                        "com_port_handshake_end_wait_ms": 100,
                        "send_per_ledstrip_length": True,
                        "use_compression": True,
                        "test_on_connect": True,
                        "number_of_leds": [0] * 8,
                    }
                )
        else:
            self._remove_controller_by_name_and_type("Teensy 1", "TeensyStripController")

    def _remove_strips_for_controllers(self, controller_names):
        names = {name.strip() for name in controller_names if str(name).strip()}
        if not names:
            return 0
        before = len(self.led_strips)
        self.led_strips = [s for s in self.led_strips if s.get("output_controller_name", "").strip() not in names]
        if len(self.led_strips) != before:
            self._resequence_strip_first_leds()
        return before - len(self.led_strips)

    def _detect_selected_devices(self, include_wemos: bool, include_teensy: bool, include_sainsmart: bool, include_aled: bool):
        imported = []
        removed = []

        if not include_wemos:
            removed_names = self._remove_controllers_by_type({"WemosD1MPStripController"})
            removed_strips = self._remove_strips_for_controllers(removed_names)
            if removed_names:
                removed.append("Wemos")
            if removed_strips:
                removed.append(f"{removed_strips} Wemos strip(s)")

        if not include_teensy:
            removed_names = self._remove_controllers_by_type({"TeensyStripController"})
            removed_strips = self._remove_strips_for_controllers(removed_names)
            if removed_names:
                removed.append("Teensy")
            if removed_strips:
                removed.append(f"{removed_strips} Teensy strip(s)")

        if not include_sainsmart and self.imported_sainsmart_state is not None:
            self.imported_sainsmart_state = None
            removed.append("Sainsmart")

        if not include_aled and self.led_strips:
            removed.append(f"{len(self.led_strips)} addressable strip(s)")
            self.led_strips = []

        if include_wemos:
            wemos_tab = self._find_wemos_tab()
            port = ""
            baud = 921600
            if wemos_tab is not None:
                if not bool(wemos_tab.save_state_var.get()):
                    port = ""
                else:
                    port = wemos_tab.port_var.get().strip()
                    baud = self._safe_int(wemos_tab.baud_var.get(), 921600)
                    if not port:
                        devices = collect_wemos_usb_devices()
                        port_details = collect_serial_port_details()
                        matches = []
                        for dev in devices:
                            match = match_serial_port_for_device(dev, port_details)
                            if match and match not in matches:
                                matches.append(match)
                        port = best_serial_port(matches) or ""
                        if port:
                            wemos_tab.port_var.set(port)
            if port:
                self._upsert_controller(
                    {
                        "name": "Wemos 1",
                        "type": "WemosD1MPStripController",
                        "com_port_name": port,
                        "com_port_dtr_enable": True,
                        "com_port_timeout_ms": 300,
                        "com_port_baud_rate": baud,
                        "com_port_open_wait_ms": 300,
                        "com_port_handshake_start_wait_ms": 100,
                        "com_port_handshake_end_wait_ms": 100,
                        "send_per_ledstrip_length": True,
                        "use_compression": True,
                        "test_on_connect": True,
                        "number_of_leds": [0] * 8,
                    }
                )
                imported.append(f"Wemos: {port}")
            elif wemos_tab is not None and include_wemos and not bool(wemos_tab.save_state_var.get()):
                self.log("Cabinet detect skipped Wemos: Save state for cabinet.xml is unchecked.")

        if include_teensy:
            teensy_tab = self._find_teensy_tab()
            port = ""
            if teensy_tab is not None:
                if bool(teensy_tab.save_state_var.get()):
                    port = teensy_tab.port_var.get().strip()
                    if not port:
                        devices = collect_usb_devices_by_tokens(["16c0:", "teensy", "pjrc"])
                        port_details = collect_serial_port_details()
                        matches = []
                        for dev in devices:
                            match = match_serial_port_for_device(dev, port_details)
                            if match and match not in matches:
                                matches.append(match)
                        port = best_serial_port(matches) or ""
                        if port:
                            teensy_tab.port_var.set(port)
            if port:
                self._upsert_controller(
                    {
                        "name": "Teensy 1",
                        "type": "TeensyStripController",
                        "com_port_name": port,
                        "com_port_dtr_enable": True,
                        "com_port_timeout_ms": 300,
                        "com_port_baud_rate": 2000000,
                        "com_port_open_wait_ms": 300,
                        "com_port_handshake_start_wait_ms": 100,
                        "com_port_handshake_end_wait_ms": 100,
                        "send_per_ledstrip_length": True,
                        "use_compression": True,
                        "test_on_connect": True,
                        "number_of_leds": [0] * 8,
                    }
                )
                imported.append(f"Teensy: {port}")
            elif teensy_tab is not None and include_teensy and not bool(teensy_tab.save_state_var.get()):
                self.log("Cabinet detect skipped Teensy: Save state for cabinet.xml is unchecked.")

        if include_sainsmart:
            sainsmart_tab = self._find_sainsmart_tab()
            if sainsmart_tab is not None and bool(sainsmart_tab.enabled_var.get()):
                self.imported_sainsmart_state = copy.deepcopy(sainsmart_tab._current_state())
                self.imported_sainsmart_state["enabled"] = True
                imported.append(f"Sainsmart: {self.imported_sainsmart_state.get('serial_number', '(unknown)')}")
            elif sainsmart_tab is not None:
                self.log("Cabinet detect skipped Sainsmart: Save state for cabinet.xml is unchecked.")
        else:
            self.imported_sainsmart_state = None

        self._refresh_controller_list()
        self._refresh_strip_list()
        self._generate_summary()
        if imported:
            self.log("Cabinet detect imported: " + ", ".join(imported))
        if removed:
            self.log("Cabinet detect removed: " + ", ".join(removed))
        else:
            if not imported:
                self.log("Cabinet detect completed with no matching devices imported.")

    def _default_sainsmart_channel_names(self, base):
        return [f"{base}.{idx:02d}" for idx in range(1, 9)]

    def _sainsmart_output_ref(self, controller_name: str, idx: int) -> str:
        base = (controller_name or "Sainsmart 1").strip() or "Sainsmart 1"
        return f"{base}\\{base}.{idx:02d}"

    def _import_sainsmart_state(self):
        tab = self._find_sainsmart_tab()
        if tab is None:
            messagebox.showwarning("Import Sainsmart Settings", "Sainsmart tab is not available.")
            return
        state = tab._current_state()
        self.imported_sainsmart_state = copy.deepcopy(state)
        self.imported_sainsmart_state["enabled"] = True
        self._generate_summary(sainsmart_override=state)
        self.log("Imported Sainsmart settings into cabinet configurator preview.")

    def _collect_config(self):
        self._sync_saved_controller_state()
        tab = self._find_sainsmart_tab()
        if self.imported_sainsmart_state is not None:
            sainsmart = copy.deepcopy(self.imported_sainsmart_state)
        else:
            sainsmart = tab._current_state() if tab is not None else {
            "enabled": False,
            "controller_name": "Sainsmart 1",
            "serial_number": "0x0403:0x6001:12345678",
            "controller_id": 0,
            "port_number": 0,
            "ledwiz_number": 40,
            "channel_names": self._default_sainsmart_channel_names("Sainsmart 1"),
            }
        return {
            "cabinet_name": self.cfg_name_var.get().strip() or "My Cabinet",
            "ledwiz_number": self._safe_int(self.cfg_ledwiz_var.get(), 30),
            "controllers": copy.deepcopy(self.controllers),
            "led_strips": copy.deepcopy(self.led_strips),
            "sainsmart": sainsmart,
        }

    def _config_to_xml_root(self, sainsmart_override=None):
        cfg = self._collect_config()
        if sainsmart_override is not None:
            cfg["sainsmart"] = copy.deepcopy(sainsmart_override)
        root = ET.Element(
            "Cabinet",
            {"xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance", "xmlns:xsd": "http://www.w3.org/2001/XMLSchema"},
        )
        if cfg.get("sainsmart", {}).get("enabled"):
            self._write_xml_value(root, "AutoConfigEnabled", "false")
        self._write_xml_value(root, "Name", cfg["cabinet_name"])

        output_controllers = ET.SubElement(root, "OutputControllers")
        sainsmart = cfg.get("sainsmart", {})
        strip_counts_by_controller = {}
        for strip in cfg["led_strips"]:
            controller_name = str(strip.get("output_controller_name", "") or "").strip()
            output_input = self._safe_int(strip.get("output_input", 1), 1)
            if not controller_name or output_input < 1 or output_input > 8:
                continue
            strip_led_count = max(1, int(strip.get("width", 1))) * max(1, int(strip.get("height", 1)))
            controller_counts = strip_counts_by_controller.setdefault(controller_name, [0] * 8)
            controller_counts[output_input - 1] += strip_led_count
        if sainsmart.get("enabled"):
            s_ctrl = ET.SubElement(output_controllers, "FT245RBitbangController", {"Name": sainsmart.get("controller_name", "Sainsmart 1")})
            self._write_xml_value(s_ctrl, "SerialNumber", sainsmart.get("serial_number", "0x0403:0x6001:12345678"))
            self._write_xml_value(s_ctrl, "Id", int(sainsmart.get("port_number", sainsmart.get("controller_id", 0))))

        for c in cfg["controllers"]:
            ctrl = ET.SubElement(output_controllers, c.get("type") or "WemosD1MPStripController")
            controller_name = c.get("name", "Controller")
            self._write_xml_value(ctrl, "Name", controller_name)
            leds = strip_counts_by_controller.get(controller_name, [0] * 8)
            for i in range(8):
                self._write_xml_value(ctrl, f"NumberOfLedsStrip{i + 1}", int(leds[i]) if i < len(leds) else 0)
            self._write_xml_value(ctrl, "ComPortName", c.get("com_port_name") or default_controller_port())
            self._write_xml_value(ctrl, "ComPortDtrEnable", str(bool(c.get("com_port_dtr_enable", True))).lower())
            self._write_xml_value(ctrl, "ComPortTimeOutMs", int(c.get("com_port_timeout_ms", 300)))
            self._write_xml_value(ctrl, "ComPortBaudRate", int(c.get("com_port_baud_rate", 2000000)))
            self._write_xml_value(ctrl, "ComPortOpenWaitMs", int(c.get("com_port_open_wait_ms", 300)))
            self._write_xml_value(ctrl, "ComPortHandshakeStartWaitMs", int(c.get("com_port_handshake_start_wait_ms", 100)))
            self._write_xml_value(ctrl, "ComPortHandshakeEndWaitMs", int(c.get("com_port_handshake_end_wait_ms", 100)))
            self._write_xml_value(ctrl, "SendPerLedstripLength", str(bool(c.get("send_per_ledstrip_length", True))).lower())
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
                self._write_xml_value(out, "OutputName", self._sainsmart_output_ref(s_name, idx))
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
            self._write_xml_value(out, "LedWizEquivalentOutputNumber", ((output_input - 1) * 3) + 1)
        self._write_xml_value(ledwiz, "LedWizNumber", cfg["ledwiz_number"])
        return root

    def _xml_root_to_config(self, root):
        def child_text(node, tag, default=""):
            child = node.find(tag)
            return child.text if child is not None and child.text is not None else default

        def local_tag(tag):
            return tag.split("}", 1)[-1] if "}" in tag else tag

        data = {"cabinet_name": child_text(root, "Name", "My Cabinet"), "ledwiz_number": 30, "controllers": [], "led_strips": []}
        oc = root.find("OutputControllers")
        if oc is not None:
            for cnode in list(oc):
                ctype = local_tag(cnode.tag)
                if ctype == "FT245RBitbangController":
                    continue
                c = {
                    "name": child_text(cnode, "Name", "Controller"),
                    "type": ctype,
                    "com_port_name": child_text(cnode, "ComPortName", default_controller_port()),
                    "com_port_dtr_enable": self._text_to_bool(child_text(cnode, "ComPortDtrEnable", "true"), True),
                    "com_port_timeout_ms": self._safe_int(child_text(cnode, "ComPortTimeOutMs", "300"), 300),
                    "com_port_baud_rate": self._safe_int(child_text(cnode, "ComPortBaudRate", "2000000"), 2000000),
                    "com_port_open_wait_ms": self._safe_int(child_text(cnode, "ComPortOpenWaitMs", "300"), 300),
                    "com_port_handshake_start_wait_ms": self._safe_int(child_text(cnode, "ComPortHandshakeStartWaitMs", "100"), 100),
                    "com_port_handshake_end_wait_ms": self._safe_int(child_text(cnode, "ComPortHandshakeEndWaitMs", "100"), 100),
                    "send_per_ledstrip_length": self._text_to_bool(child_text(cnode, "SendPerLedstripLength", "true"), True),
                    "use_compression": self._text_to_bool(child_text(cnode, "UseCompression", "true"), True),
                    "test_on_connect": self._text_to_bool(child_text(cnode, "TestOnConnect", "true"), True),
                    "number_of_leds": [self._safe_int(child_text(cnode, f"NumberOfLedsStrip{i + 1}", "0"), 0) for i in range(8)],
                }
                data["controllers"].append(c)
        toys = root.find("Toys")
        ledwiz_output_numbers = {}
        if toys is not None:
            for lw in toys.findall("LedWizEquivalent"):
                lw_name = child_text(lw, "Name", "").strip()
                outputs_node = lw.find("Outputs")
                if outputs_node is not None:
                    for out in outputs_node.findall("LedWizEquivalentOutput"):
                        output_name = child_text(out, "OutputName", "").strip()
                        output_number = self._safe_int(child_text(out, "LedWizEquivalentOutputNumber", "1"), 1)
                        if output_name:
                            ledwiz_output_numbers[output_name] = output_number
                if lw_name.startswith("LedWizEquivalent "):
                    data["ledwiz_number"] = self._safe_int(child_text(lw, "LedWizNumber", "30"), 30)
            for snode in toys.findall("LedStrip"):
                strip_name = child_text(snode, "Name", "LedStrip")
                dof_output_number = ledwiz_output_numbers.get(strip_name, 1)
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
                        "output_input": dof_port_to_controller_slot(dof_output_number),
                    }
                )
        return data

    def _apply_config(self, data):
        self.cfg_name_var.set(data.get("cabinet_name", "My Cabinet"))
        self.cfg_ledwiz_var.set(str(int(data.get("ledwiz_number", 30))))
        self.controllers = copy.deepcopy(data.get("controllers", []))
        self.led_strips = copy.deepcopy(data.get("led_strips", []))
        self._refresh_controller_list()
        self._resequence_strip_first_leds()
        self._refresh_strip_list()

    def _preview_xml_popup(self):
        xml_text = self._xml_to_string(self._config_to_xml_root())
        self.summary.delete("1.0", "end")
        self.summary.insert("1.0", xml_text)
        self._show_text_dialog("cabinet.xml Preview", xml_text)

    def _generate_summary(self, sainsmart_override=None):
        xml_text = self._xml_to_string(self._config_to_xml_root(sainsmart_override=sainsmart_override))
        self.summary.delete("1.0", "end")
        self.summary.insert("1.0", xml_text)

    def _save_config(self):
        root = self._config_to_xml_root()
        default_dir = self.DEFAULT_CONFIG_DIR
        filename = "cabinet.xml"
        use_default_dir = messagebox.askyesno(
            "Save Cabinet Config",
            "Do you want to save this cabinet.xml in:\n\n"
            f"{default_dir}\n\n"
            "Choose Yes to save there directly, or No to pick another location.",
            default=messagebox.YES,
        )
        if use_default_dir:
            default_dir.mkdir(parents=True, exist_ok=True)
            path = default_dir / filename
        else:
            path = filedialog.asksaveasfilename(
                title="Save Cabinet Config",
                initialdir=str(default_dir),
                initialfile=filename,
                defaultextension=".xml",
                filetypes=[("XML Files", "*.xml")],
            )
            if not path:
                return
            path = Path(path)
        path.write_text(self._xml_to_string(root), encoding="utf-8")
        self.cabinet_xml_filename_hint = path.name
        self.log(f"Saved XML: {path}")
        self._generate_summary()

    def _load_config(self):
        path = filedialog.askopenfilename(
            title="Load Cabinet Config",
            initialdir=str(self.DEFAULT_CONFIG_DIR),
            filetypes=[("XML Files", "*.xml")],
        )
        if not path:
            return
        tree = ET.parse(path)
        self._apply_config(self._xml_root_to_config(tree.getroot()))
        self.cabinet_xml_filename_hint = Path(path).name
        self.log(f"Loaded XML: {path}")

    def _sanitize_cabinet_filename_from_name(self):
        name = self.cfg_name_var.get().strip() or "cabinet"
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
        return "<?xml version=\"1.0\" encoding=\"utf-8\"?>\n" + ET.tostring(clone, encoding="unicode") + "\n"

    def _save_global_config(self):
        path = filedialog.asksaveasfilename(
            title="Save GlobalConfig_B2SServer.xml",
            initialdir=str(self.DEFAULT_CONFIG_DIR),
            initialfile="GlobalConfig_B2SServer.xml",
            defaultextension=".xml",
            filetypes=[("XML Files", "*.xml")],
        )
        if not path:
            return
        Path(path).write_text(self._global_config_to_xml_string(), encoding="utf-8")
        self.log(f"Saved GlobalConfig XML: {path}")


class PlaceholderTab(BaseTab):
    def __init__(self, master, app, title: str, description: str):
        self.title = title
        super().__init__(master, app)
        box = ttk.LabelFrame(self, text=title, padding=12)
        box.pack(fill="both", expand=True)
        ttk.Label(box, text=description, justify="left", wraplength=780).pack(anchor="nw")


class PinOneTab(BaseTab):
    title = "PinOne"
    PRODUCT_URL = "https://www.clevelandsoftwaredesign.com/pinball-parts/p/virtual-pinball-pinone-mini-machine"
    DOCS_URL = "https://pinball-docs.clevelandsoftwaredesign.com/docs/PinOne/"
    CONFIG_URL = "https://pinball-docs.clevelandsoftwaredesign.com/docs/PinOne/Configuring/"
    OUTPUT_COUNT = 31
    INPUT_COUNT = 24
    DETECT_PACKET = bytes([0, 251, 0, 0, 0, 0, 0, 0, 0])
    DETECT_RESPONSE = "DEBUG,CSD Board Connected"
    DETECT_RESPONSE_FALLBACK = "N" * len(DETECT_PACKET)
    ADMIN_PACKET = 250
    ADMIN_BUTTONS = 1
    ADMIN_OFF = 255
    OUTPUT_SINGLE_PACKET = 252
    OUTPUT_BAUD = 9600
    OUTPUT_UI_FLASH_MS = 120

    def __init__(self, master, app, **kwargs):
        super().__init__(master, app, **kwargs)
        self.port_var = tk.StringVar()
        self.detect_status_var = tk.StringVar(value="Not Detected")
        self.detect_summary_var = tk.StringVar(value="No PinOne board detected.")
        self.joystick_var = tk.StringVar()
        self.input_status_var = tk.StringVar(value="Not running")
        self.pulse_ms_var = tk.StringVar(value="250")
        self.output_values = [0] * self.OUTPUT_COUNT
        self.output_buttons = []
        self.input_buttons = []
        self.output_popup = None
        self.output_popup_inner = None
        self.input_popup = None
        self.input_popup_inner = None
        self.pinone_ports = []
        self.joystick_paths = []
        self.output_serial = None
        self.output_serial_port = ""
        self.output_flash_after = {}
        self.output_ready = False
        self.input_serial = None
        self.input_serial_port = ""
        self.input_reader_active = False
        self.input_open_requested = False
        self.joystick_fd = None
        self.input_event_fd = None
        self.input_event_fds = []
        self.input_event_path = ""
        self.input_event_paths = []
        self.input_event_button_map = {}
        self.joystick_poll_after = None
        self.js_button_values = [0] * self.INPUT_COUNT

        hero = ttk.Frame(self)
        hero.pack(fill="x")

        overview = ttk.LabelFrame(hero, text="PinOne Overview", padding=12)
        overview.pack(side="left", fill="both", expand=True)
        ttk.Label(
            overview,
            text=(
                "PinOne is a newer Cleveland Software Design controller platform for virtual pinball. "
                "The PinOne Mini Machine is a plug-and-play controller setup that can be used as a "
                "standalone mini pinball controller and configured with the PinOne configuration tool."
            ),
            justify="left",
            wraplength=640,
        ).pack(anchor="w")

        actions = ttk.Frame(overview)
        actions.pack(fill="x", pady=(12, 0))
        ttk.Button(actions, text="Open Product Page", command=lambda: self._open_url(self.PRODUCT_URL)).pack(side="left")
        ttk.Button(actions, text="Open PinOne Docs", command=lambda: self._open_url(self.DOCS_URL)).pack(side="left", padx=(8, 0))
        ttk.Button(actions, text="Open Config Tool Docs", command=lambda: self._open_url(self.CONFIG_URL)).pack(
            side="left", padx=(8, 0)
        )

        preview_box = ttk.LabelFrame(hero, text="Preview", padding=6)
        preview_box.pack(side="left", anchor="n", padx=(10, 0))
        self.preview_canvas = tk.Canvas(
            preview_box,
            width=280,
            height=170,
            bg="#20252b",
            highlightthickness=1,
            highlightbackground="#4c5562",
        )
        self.preview_canvas.pack()

        detect_box = ttk.LabelFrame(self, text="PinOne Detection", padding=10)
        detect_box.pack(fill="x", pady=(10, 0))
        detect_row = ttk.Frame(detect_box)
        detect_row.pack(fill="x")
        ttk.Button(detect_row, text="Detect PinOne", command=self.detect_device).pack(side="left")
        ttk.Button(detect_row, text="Refresh Ports", command=self._refresh_serial_options).pack(side="left", padx=(8, 0))
        ttk.Button(detect_row, text="Read PinOne Info", command=self._read_pinone_info).pack(side="left", padx=(8, 0))
        status_row = ttk.Frame(detect_box)
        status_row.pack(fill="x", pady=(8, 0))
        ttk.Label(status_row, text="Status:").pack(side="left")
        self.detect_status_label = ttk.Label(status_row, textvariable=self.detect_status_var)
        self.detect_status_label.pack(side="left", padx=(8, 0))
        ttk.Button(detect_row, text="Output Test", command=self._show_output_popup).pack(side="left", padx=(12, 0))
        ttk.Button(detect_row, text="Buttons Test", command=self._show_input_popup).pack(side="left", padx=(8, 0))
        ttk.Label(detect_box, text="Serial Port").pack(anchor="w", pady=(8, 0))
        self.port_combo = ttk.Combobox(detect_box, textvariable=self.port_var, state="readonly")
        self.port_combo.pack(fill="x", pady=(4, 0))
        ttk.Label(detect_box, textvariable=self.detect_summary_var, foreground="#5f6b7a", justify="left").pack(anchor="w", pady=(8, 0))
        self.info = tk.Text(detect_box, height=2, wrap="word")
        self.info.pack(fill="x", pady=(8, 0))
        self.info.insert(
            "end",
            "PinOne detect scans serial ports at 2000000 baud and expects the PinOne board handshake response.\n",
        )
        self.info.configure(state="disabled")

        input_row = ttk.Frame(self)
        input_row.pack(fill="x", pady=(8, 0))
        ttk.Label(input_row, text="Input Device").pack(side="left")
        self.joystick_combo = ttk.Combobox(input_row, textvariable=self.joystick_var, state="readonly", width=46)
        self.joystick_combo.pack(side="left", padx=(8, 12))
        ttk.Button(input_row, text="Detect Inputs", command=self._detect_input_device).pack(side="left")
        ttk.Label(input_row, textvariable=self.input_status_var, foreground="#5f6b7a").pack(side="left", padx=(12, 0))

        self._set_detect_status(False)
        self._load_preview()
        self._refresh_serial_options()
        self._refresh_joystick_options()

    def refresh(self):
        self._refresh_serial_options()
        self._refresh_joystick_options()

    def _set_detect_status(self, detected: bool, detail: str = ""):
        if detected:
            self.detect_status_var.set(f"Detected: {detail}" if detail else "Detected")
            self.detect_status_label.configure(foreground="#0a7a0a")
        else:
            self.detect_status_var.set("Not Detected")
            self.detect_status_label.configure(foreground="#a00000")

    def _refresh_serial_options(self):
        current = self.port_var.get().strip()
        ports = serial_ports()
        self.port_combo["values"] = ports
        if current and current in ports:
            self.port_var.set(current)
        elif ports:
            self.port_var.set(ports[0])
        else:
            self.port_var.set("")
        return ports

    def _set_info_text(self, text: str):
        self.info.configure(state="normal")
        self.info.delete("1.0", "end")
        self.info.insert("end", text.rstrip() + "\n")
        self.info.configure(state="disabled")

    def _load_preview(self):
        candidates = [asset_path("Pinone.png"), asset_path("pinone.png")]
        c = self.preview_canvas
        c.delete("all")
        image_path = next((p for p in candidates if p.exists()), None)
        if image_path is None:
            c.create_text(140, 85, text="PinOne\npreview", fill="#f0f3f7", font=("TkDefaultFont", 12, "bold"))
            return
        try:
            image = tk.PhotoImage(file=str(image_path))
            width = max(image.width(), 1)
            height = max(image.height(), 1)
            scale = max((width + 279) // 280, (height + 159) // 160, 1)
            if scale > 1:
                image = image.subsample(scale, scale)
            self.preview_image = image
            c.create_image(140, 85, image=image)
        except Exception:
            c.create_text(140, 85, text="PinOne\npreview", fill="#f0f3f7", font=("TkDefaultFont", 12, "bold"))

    def _detect_input_device(self):
        paths = self._refresh_joystick_options()
        port = self._pinone_output_port()
        if port:
            self.joystick_var.set(port)
            self.input_status_var.set(f"Ready: {port}")
            if hasattr(self, "input_popup_status_var"):
                self.input_popup_status_var.set(f"Ready: {port}")
            self.log(f"PinOne input detect: serial {port}")
        elif paths:
            self.joystick_var.set(paths[0])
            self.input_status_var.set(f"Ready: {paths[0]}")
            if hasattr(self, "input_popup_status_var"):
                self.input_popup_status_var.set(f"Ready: {paths[0]}")
            self.log(f"PinOne input detect: {paths[0]}")
        else:
            self.input_status_var.set("No PinOne input device found")
            if hasattr(self, "input_popup_status_var"):
                self.input_popup_status_var.set("No PinOne input device found.")
            self.log("PinOne input detect: no serial or joystick input path found.")

    def _pinone_probe_matches(self, text: str) -> bool:
        raw = str(text or "")
        if not raw:
            return False
        if self.DETECT_RESPONSE in raw:
            return True
        if raw.strip() == self.DETECT_RESPONSE_FALLBACK:
            return True
        normalized = raw.replace("\x00", " ").replace("\r", " ").replace("\n", " ").lower()
        compact = " ".join(normalized.split())
        return ("board connected" in compact) and ("csd" in compact or "pinone" in compact)

    @staticmethod
    def _pinone_port_sort_key(port: str):
        low = str(port or "").lower()
        return (0 if "/dev/serial/by-id/" in low else 1, len(low), low)

    @staticmethod
    def _pinone_input_sort_key(path: str):
        low = str(path or "").lower()
        return (0 if "/js" in low else 1, len(low), low)

    @staticmethod
    def _linux_usb_device_key(sysfs_path: str):
        txt = str(sysfs_path or "").strip()
        if not txt:
            return ""
        parts = [part for part in txt.split("/") if part]
        last_usb_seg = ""
        for idx, part in enumerate(parts):
            if re.fullmatch(r"\d+-\d+(?:\.\d+)*", part):
                last_usb_seg = "/" + "/".join(parts[: idx + 1])
        return last_usb_seg or txt

    def _collect_pinone_input_devices(self):
        if not sys.platform.startswith("linux"):
            return []

        def _read_text(path: Path):
            try:
                return path.read_text(encoding="utf-8", errors="ignore").strip()
            except Exception:
                return ""

        out = []
        for pattern, kind in (("/sys/class/input/js*", "js"), ("/sys/class/input/event*", "event")):
            for entry in sorted(glob.glob(pattern)):
                base = Path(entry)
                devnode = f"/dev/input/{base.name}"
                if not os.path.exists(devnode):
                    continue
                dev_dir = base / "device"
                try:
                    resolved = dev_dir.resolve()
                except Exception:
                    resolved = dev_dir
                out.append(
                    {
                        "path": devnode,
                        "kind": kind,
                        "name": _read_text(dev_dir / "name") or _read_text(dev_dir / "device" / "name") or base.name,
                        "sysfs_path": str(resolved),
                        "usb_key": self._linux_usb_device_key(str(resolved)),
                    }
                )
        return out

    def _refresh_joystick_options(self):
        current = self.joystick_var.get().strip()
        serial_input = self._pinone_output_port()
        devices = self._collect_pinone_input_devices()
        preferred = []
        seen = set()
        if serial_input:
            preferred.append(serial_input)
            seen.add(serial_input)
        for dev in devices:
            path = str(dev.get("path", "") or "").strip()
            usb_key = str(dev.get("usb_key", "") or "").strip()
            if not path:
                continue
            if path.startswith("/dev/input/event") and usb_key:
                has_js = any(
                    str(other.get("usb_key", "") or "").strip() == usb_key and str(other.get("path", "") or "").startswith("/dev/input/js")
                    for other in devices
                )
                if has_js:
                    continue
            if path not in seen:
                seen.add(path)
                preferred.append(path)
        self.joystick_paths = sorted(preferred, key=self._pinone_input_sort_key)
        self.joystick_combo["values"] = self.joystick_paths
        if current and current in self.joystick_paths:
            self.joystick_var.set(current)
        elif self.joystick_paths:
            self.joystick_var.set(self.joystick_paths[0])
        else:
            self.joystick_var.set("")
        return self.joystick_paths

    def _match_pinone_related_input(self, path: str, kind: str):
        selected = str(path or "").strip()
        if not selected:
            return ""
        target_kind = "event" if str(kind) == "event" else "js"
        selected_name = Path(selected).name
        sys_base = Path("/sys/class/input") / selected_name / "device"
        if not sys_base.exists():
            return ""
        try:
            selected_sysfs = str(sys_base.resolve())
        except Exception:
            selected_sysfs = str(sys_base)
        selected_usb = self._linux_usb_device_key(selected_sysfs)
        if not selected_usb:
            return ""
        for dev in self._collect_pinone_input_devices():
            if dev.get("kind") != target_kind:
                continue
            if dev.get("usb_key") == selected_usb:
                return str(dev.get("path", "") or "")
        return ""

    def _open_pinone_serial(self, port: str, rts_enabled: bool = True, detect_mode: bool = False):
        ser_obj = serial.Serial(
            port=port,
            baudrate=2000000,
            bytesize=8,
            parity="N",
            stopbits=1,
            timeout=0.5,
            write_timeout=0.5,
            xonxoff=False,
            rtscts=False,
            dsrdtr=False,
        )
        ser_obj.newline = b"\r\n"
        try:
            ser_obj.dtr = True
            ser_obj.rts = bool(rts_enabled)
        except Exception:
            pass
        time.sleep(0.02)
        if detect_mode:
            with contextlib.suppress(Exception):
                ser_obj.reset_input_buffer()
                ser_obj.reset_output_buffer()
            time.sleep(0.25)
        return ser_obj

    def _refresh_output_popup(self):
        if self.output_popup_inner is None:
            return
        for child in self.output_popup_inner.winfo_children():
            child.destroy()
        self.output_buttons = []
        columns = 4
        for idx in range(self.OUTPUT_COUNT):
            port = idx + 1
            btn = tk.Button(
                self.output_popup_inner,
                text=f"Port {port}",
                width=16,
                state=("normal" if self.output_ready else "disabled"),
                command=lambda n=port: self._pulse_output(n),
            )
            btn.grid(row=idx // columns, column=idx % columns, padx=6, pady=6, sticky="ew")
            self.output_buttons.append(btn)
        for col in range(columns):
            self.output_popup_inner.grid_columnconfigure(col, weight=1)

    def _set_output_ready(self, ready: bool):
        self.output_ready = bool(ready)
        for btn in self.output_buttons:
            btn.configure(state=("normal" if self.output_ready else "disabled"))

    def _place_popup_near_top(self, dlg, width: int, height: int, x_offset: int = 40, y_offset: int = 40):
        with contextlib.suppress(Exception):
            self.update_idletasks()
            dlg.update_idletasks()
            base_x = self.winfo_rootx()
            base_y = self.winfo_rooty()
            app_w = max(1, self.winfo_width())
            x = max(0, base_x + min(x_offset, max(0, app_w - width - 20)))
            y = max(0, base_y + y_offset)
            dlg.geometry(f"{width}x{height}+{x}+{y}")

    def _present_popup(self, dlg):
        with contextlib.suppress(Exception):
            dlg.deiconify()
            dlg.lift()
            dlg.attributes("-topmost", True)
            dlg.focus_force()
            dlg.after(300, lambda: dlg.attributes("-topmost", False) if dlg.winfo_exists() else None)

    def _ensure_output_popup(self):
        if self.output_popup is not None and self.output_popup.winfo_exists():
            return self.output_popup
        dlg = tk.Toplevel(self)
        dlg.title("PinOne Output Test")
        self._place_popup_near_top(dlg, 720, 520)
        dlg.transient(self.winfo_toplevel())
        outer = ttk.Frame(dlg, padding=10)
        outer.pack(fill="both", expand=True)
        top = ttk.Frame(outer)
        top.pack(fill="x")
        ttk.Label(top, text="Pulse outputs one at a time. Use the main tab to pick the serial port and pulse length.").pack(
            side="left", anchor="w"
        )
        self.output_status_var = tk.StringVar(value="Opening output session...")
        ttk.Label(top, textvariable=self.output_status_var, foreground="#5f6b7a").pack(side="right")
        canvas = tk.Canvas(outer, highlightthickness=0)
        scroll = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side="left", fill="both", expand=True, pady=(10, 0))
        scroll.pack(side="right", fill="y", pady=(10, 0))
        inner = ttk.Frame(canvas)
        popup_window = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(popup_window, width=max(e.width - 2, 1)))
        dlg.protocol("WM_DELETE_WINDOW", self._hide_output_popup)
        self.output_popup = dlg
        self.output_popup_inner = inner
        self._refresh_output_popup()
        return dlg

    def _show_output_popup(self):
        dlg = self._ensure_output_popup()
        self._refresh_output_popup()
        self._set_output_ready(False)
        self.output_status_var.set("Opening output session...")
        self._present_popup(dlg)
        self._warm_output_session()

    def _hide_output_popup(self):
        if self.output_popup is not None and self.output_popup.winfo_exists():
            self.output_popup.withdraw()
        self._set_output_ready(False)
        if hasattr(self, "output_status_var"):
            self.output_status_var.set("Opening output session...")

        def task():
            self._close_output_serial()

        self.app.run_async(task, on_error_message="PinOne output session close failed")

    def _warm_output_session(self):
        selected_port = self._pinone_output_port()
        if not selected_port or serial is None:
            return

        def task():
            self._ensure_output_serial(selected_port)
            self.log(f"PinOne output session ready via {selected_port}")
            self.after(0, lambda: self._set_output_ready(True))
            self.after(0, lambda: self.output_status_var.set(f"Ready: {selected_port}"))

        self.app.run_async(task, on_error_message="PinOne output session setup failed")

    def _build_input_popup_rows(self):
        if self.input_popup_inner is None:
            return
        for child in self.input_popup_inner.winfo_children():
            child.destroy()
        self.input_buttons = []
        columns = 2
        for idx in range(self.INPUT_COUNT):
            btn = tk.Button(
                self.input_popup_inner,
                text=f"Button {idx + 1:02d}: OFF",
                width=28,
                state="disabled",
                disabledforeground="#222222",
                bg="#d9d9d9",
                relief="raised",
                anchor="w",
            )
            btn.grid(row=idx // columns, column=idx % columns, padx=6, pady=6, sticky="ew")
            self.input_buttons.append(btn)
        for col in range(columns):
            self.input_popup_inner.grid_columnconfigure(col, weight=1)
        self._refresh_input_buttons()

    def _ensure_input_popup(self):
        if self.input_popup is not None and self.input_popup.winfo_exists():
            return self.input_popup
        dlg = tk.Toplevel(self)
        dlg.title("PinOne Input Test")
        dlg.geometry("860x620")
        dlg.minsize(860, 620)
        self._place_popup_near_top(dlg, 860, 620, x_offset=80, y_offset=50)
        dlg.transient(self.winfo_toplevel())
        outer = ttk.Frame(dlg, padding=10)
        outer.pack(fill="both", expand=True)
        top = ttk.Frame(outer)
        top.pack(fill="x")
        ttk.Label(top, text="Live PinOne button states. The test starts automatically when this window opens.").pack(
            side="left", anchor="w"
        )
        ttk.Button(top, text="Close", command=self._hide_input_popup).pack(side="right")
        self.input_popup_status_var = tk.StringVar(value="Open the tester to monitor PinOne buttons.")
        ttk.Label(outer, textvariable=self.input_popup_status_var, foreground="#5f6b7a", justify="left").pack(
            anchor="w", pady=(8, 0)
        )
        canvas = tk.Canvas(outer, highlightthickness=0)
        scroll = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side="left", fill="both", expand=True, pady=(10, 0))
        scroll.pack(side="right", fill="y", pady=(10, 0))
        inner = ttk.Frame(canvas)
        popup_window = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(popup_window, width=max(e.width - 2, 1)))
        dlg.protocol("WM_DELETE_WINDOW", self._hide_input_popup)
        self.input_popup = dlg
        self.input_popup_inner = inner
        self._build_input_popup_rows()
        return dlg

    def _show_input_popup(self):
        dlg = self._ensure_input_popup()
        self._build_input_popup_rows()
        if hasattr(self, "input_popup_status_var"):
            self.input_popup_status_var.set("Opening input session...")
        self._present_popup(dlg)
        self.after_idle(self._start_input_test_from_popup)

    def _start_input_test_from_popup(self):
        self._start_input_test()

    def _hide_input_popup(self):
        self._stop_input_test()
        if self.input_popup is not None and self.input_popup.winfo_exists():
            self.input_popup.withdraw()

    def _probe_pinone_port(self, port: str):
        if serial is None:
            return False, ""
        try:
            with self._open_pinone_serial(port, rts_enabled=False, detect_mode=True) as ser_obj:
                ser_obj.write(self.DETECT_PACKET)
                ser_obj.flush()
                deadline = time.time() + 0.35
                chunks = []
                while time.time() < deadline:
                    line = b""
                    try:
                        line = ser_obj.readline()
                    except Exception:
                        line = b""
                    if line:
                        chunks.append(line)
                        text = b"".join(chunks).decode("utf-8", errors="ignore")
                        if self._pinone_probe_matches(text):
                            return True, text.strip()
                    else:
                        data = b""
                        with contextlib.suppress(Exception):
                            data = ser_obj.read(256)
                        if data:
                            chunks.append(data)
                            text = b"".join(chunks).decode("utf-8", errors="ignore")
                            if self._pinone_probe_matches(text):
                                return True, text.strip()
                    time.sleep(0.03)
        except Exception:
            return False, ""
        return False, (b"".join(chunks).decode("utf-8", errors="ignore").strip() if "chunks" in locals() else "")

    def _pinone_candidate_ports(self):
        ports = serial_ports()
        ranked = []
        for idx, port in enumerate(ports):
            score = 0
            low = str(port).lower()
            if "/dev/serial/by-id/" in low:
                score += 50
            if "usb" in low:
                score += 20
            if any(token in low for token in ("1a86", "wch", "ch340", "usb-serial", "usb_serial", "cp210", "ftdi", "pinone")):
                score += 30
            if any(token in low for token in ("ttyusb", "ttyacm", "serial/by-id")):
                score += 10
            ranked.append((-score, idx, port))
        ranked.sort()
        usb_like = []
        fallback = []
        seen_targets = set()
        for neg_score, _idx, port in ranked:
            target = os.path.realpath(port) or port
            if target in seen_targets:
                continue
            seen_targets.add(target)
            low = str(port).lower()
            # Prefer the actual USB-UART bridge port first; the direct PinOne CDE node is present
            # on this system but blocks open/probe for ~17s before failing.
            is_uart_bridge = any(token in low for token in ("1a86", "wch", "ch340", "cp210", "ftdi", "ttyusb"))
            is_slow_pinone_cde = "0x0e8f" in low or "clev_soft_pinone" in low
            if is_uart_bridge:
                usb_like.append(port)
            elif is_slow_pinone_cde:
                fallback.append(port)
            elif -neg_score > 0:
                usb_like.append(port)
            else:
                fallback.append(port)
        return usb_like or fallback

    def _pinone_output_port(self):
        ports = serial_ports()
        preferred = []
        fallback = []
        for port in ports:
            low = str(port).lower()
            if "0x0e8f" in low or "clev_soft_pinone" in low:
                preferred.append(port)
            elif "ttyacm" in low:
                preferred.append(port)
            else:
                fallback.append(port)
        chosen = preferred[0] if preferred else (self.port_var.get().strip() or (fallback[0] if fallback else ""))
        return chosen

    def _open_pinone_output_serial(self, port: str):
        ser_obj = serial.Serial(
            port=port,
            baudrate=self.OUTPUT_BAUD,
            bytesize=8,
            parity="N",
            stopbits=1,
            timeout=0.05,
            write_timeout=1.0,
            xonxoff=False,
            rtscts=False,
            dsrdtr=False,
        )
        ser_obj.newline = b"\r\n"
        try:
            ser_obj.dtr = True
            ser_obj.rts = True
        except Exception:
            pass
        time.sleep(0.25)
        return ser_obj

    def _send_pinone_admin(self, ser_obj, admin_value: int):
        payload = bytes([0, self.ADMIN_PACKET, int(admin_value) & 0xFF, 0, 0, 0, 0, 0, 0])
        ser_obj.write(payload)
        ser_obj.flush()

    def _parse_pinone_button_line(self, line: str):
        text = str(line or "").strip()
        if not text.startswith("B,"):
            return None
        parts = text.split(",")[1:]
        values = []
        for item in parts:
            try:
                values.append(1 if int(str(item).strip() or "0") else 0)
            except Exception:
                values.append(0)
        return values

    def _apply_pinone_button_values(self, values):
        if values is None:
            return
        if len(self.js_button_values) < len(values):
            self.js_button_values.extend([0] * (len(values) - len(self.js_button_values)))
        changed = values != self.js_button_values[: len(values)]
        for idx, value in enumerate(values):
            self.js_button_values[idx] = value
        if changed:
            self._refresh_input_buttons()

    def _pinone_input_reader(self, ser_obj, port: str):
        while self.input_reader_active and self.input_serial is ser_obj:
            try:
                self._send_pinone_admin(ser_obj, self.ADMIN_BUTTONS)
            except Exception as exc:
                self.log(f"PinOne serial input write failed: {exc}")
                self.after(0, self._stop_input_test)
                return
            got_state = False
            deadline = time.time() + 0.30
            while self.input_reader_active and self.input_serial is ser_obj and time.time() < deadline:
                try:
                    line = ser_obj.readline().decode("utf-8", errors="ignore")
                except Exception as exc:
                    self.log(f"PinOne serial input read failed: {exc}")
                    self.after(0, self._stop_input_test)
                    return
                if not line:
                    continue
                values = self._parse_pinone_button_line(line)
                if values is None:
                    self.log(f"PinOne input raw: {line.strip()}")
                    continue
                self.log(f"PinOne input state: {','.join(str(v) for v in values[:24])}")
                self.after(0, lambda vals=values: self._apply_pinone_button_values(vals))
                got_state = True
                break
            if not got_state:
                time.sleep(0.05)

    def _detect_pinone_ports(self):
        found = []
        start = time.time()
        self.log("PinOne timing: candidate scan start")
        candidates = self._pinone_candidate_ports()
        self.log(f"PinOne timing: candidate scan done in {time.time() - start:.3f}s ({len(candidates)} candidate(s))")
        for port in candidates:
            probe_start = time.time()
            self.log(f"PinOne timing: probe start {port}")
            ok, detail = self._probe_pinone_port(port)
            self.log(f"PinOne timing: probe done {port} in {time.time() - probe_start:.3f}s")
            if detail:
                self.log(f"PinOne probe {port}: {detail}")
            if ok:
                found.append(port)
                break
        return found

    def _read_pinone_info(self):
        self._refresh_serial_options()
        selected = self.port_var.get().strip()
        output_port = self._pinone_output_port()
        port_details = collect_serial_port_details()
        info_lines = [
            "PinOne summary",
            "",
            "Docs:",
            "- 31 main-board outputs",
            "- 24 button inputs",
            "- 2000000 baud serial handshake",
            "",
            f"Selected port: {selected or '(none)'}",
            f"Output test port: {output_port or '(none)'}",
            "",
            "Serial ports:",
        ]
        if port_details:
            for item in port_details:
                info_lines.append(
                    f"- {item.get('device') or '(unknown)'} | {item.get('description') or 'serial device'} | "
                    f"VID:PID {item.get('vid') if item.get('vid') is not None else '----'}:"
                    f"{item.get('pid') if item.get('pid') is not None else '----'}"
                )
        else:
            info_lines.append("- (none)")
        paths = self._refresh_joystick_options()
        info_lines.extend(["", "Linux input devices:"])
        if paths:
            info_lines.extend(f"- {path}" for path in paths)
        else:
            info_lines.append("- (none)")
        self._set_info_text("\n".join(info_lines))

    def detect_device(self):
        self.detect_status_var.set("Scanning...")
        self.detect_status_label.configure(foreground="#8a6d00")
        self.detect_summary_var.set("Scanning serial ports for a PinOne board...")
        detect_started = time.time()
        self.log("PinOne timing: detect task queued")

        def task():
            task_start = time.time()
            self.log("PinOne timing: detect task start")
            ports = self._detect_pinone_ports()
            self.log(f"PinOne timing: detect task device phase done in {time.time() - task_start:.3f}s")

            def apply_result():
                ui_start = time.time()
                self.pinone_ports = ports
                self.port_combo["values"] = ports
                if ports:
                    self.port_var.set(ports[0])
                    self._set_detect_status(True, ports[0])
                    self.detect_summary_var.set(
                        f"Detected {len(ports)} PinOne board(s). PinOne documentation/config tool describes 31 outputs and 24 button inputs."
                    )
                    self.log(f"PinOne detect: {ports[0]}")
                else:
                    self.port_var.set("")
                    self._set_detect_status(False)
                    self.detect_summary_var.set("No PinOne board detected on the current serial ports.")
                    self.log("PinOne detect: no matching board found.")
                refresh_start = time.time()
                self._detect_input_device()
                self.log(f"PinOne timing: input refresh done in {time.time() - refresh_start:.3f}s")
                self.log(f"PinOne timing: apply_result done in {time.time() - ui_start:.3f}s")
                self.log(f"PinOne timing: detect total {time.time() - detect_started:.3f}s")

            self.after(0, apply_result)

        self.app.run_async(task, on_error_message="PinOne detect failed")

    def _send_output_block(self, ser_obj, block_index: int):
        start = block_index * 7
        block = self.output_values[start : start + 7]
        payload = [0, 200 + block_index]
        payload.extend(int(v) & 0xFF for v in block)
        while len(payload) < 9:
            payload.append(0)
        ser_obj.write(bytes(payload[:9]))
        ser_obj.flush()

    def _write_output_snapshot(self, ser_obj):
        for block_index in range((self.OUTPUT_COUNT + 6) // 7):
            self._send_output_block(ser_obj, block_index)
            time.sleep(0.01)

    def _send_single_output(self, ser_obj, output_index: int, output_value: int):
        payload = [0, self.OUTPUT_SINGLE_PACKET, int(output_index) & 0xFF, int(output_value) & 0xFF, 0, 0, 0, 0, 0]
        ser_obj.write(bytes(payload))
        ser_obj.flush()

    def _close_output_serial(self):
        if self.output_serial is not None:
            with contextlib.suppress(Exception):
                self.output_serial.close()
        self.output_serial = None
        self.output_serial_port = ""

    def _ensure_output_serial(self, selected_port: str):
        port = str(selected_port or "").strip()
        if not port:
            raise RuntimeError("Detect and select a PinOne board first.")
        if self.output_serial is not None and self.output_serial_port == port:
            with contextlib.suppress(Exception):
                if getattr(self.output_serial, "is_open", False):
                    return self.output_serial
        self._close_output_serial()
        ser_obj = self._open_pinone_output_serial(port)
        self.output_serial = ser_obj
        self.output_serial_port = port
        time.sleep(0.05)
        return ser_obj

    def _set_output_button_active(self, idx: int, active: bool):
        if not (0 <= idx < len(self.output_buttons)):
            return
        btn = self.output_buttons[idx]
        pending = self.output_flash_after.pop(idx, None)
        if pending is not None:
            with contextlib.suppress(Exception):
                self.after_cancel(pending)
        if active:
            btn.configure(bg="#1f7a1f", fg="white", activebackground="#2b9b2b")
        else:
            btn.configure(bg="#d9d9d9", fg="#000000", activebackground="#d9d9d9")

    def _flash_output_button(self, idx: int):
        if not (0 <= idx < len(self.output_buttons)):
            return
        self._set_output_button_active(idx, True)
        after_id = self.after(self.OUTPUT_UI_FLASH_MS, lambda n=idx: self._set_output_button_active(n, False))
        self.output_flash_after[idx] = after_id

    def _pulse_output(self, port: int):
        selected_port = self._pinone_output_port()
        if not selected_port:
            messagebox.showinfo("PinOne Output Test", "Detect and select a PinOne board first.")
            return
        if serial is None:
            messagebox.showwarning("PinOne Output Test", "pyserial is missing in this runtime.")
            return
        try:
            pulse_ms = max(20, int(str(self.pulse_ms_var.get()).strip() or "250"))
        except Exception:
            pulse_ms = 250
        idx = max(0, min(self.OUTPUT_COUNT - 1, int(port) - 1))

        def task():
            try:
                self.after(0, lambda: self._flash_output_button(idx))
                ser_obj = self._ensure_output_serial(selected_port)
                self._send_single_output(ser_obj, idx, 255)
                self.log(f"PinOne output {port} ON via {selected_port}")
                time.sleep(pulse_ms / 1000.0)
                self._send_single_output(ser_obj, idx, 0)
                self.log(f"PinOne output {port} OFF via {selected_port}")
            finally:
                self.output_values[idx] = 0
                self.after(0, lambda: self._set_output_button_active(idx, False))

        self.app.run_async(task, on_error_message=f"PinOne output {port} test failed")

    def _all_outputs_off(self):
        selected_port = self.port_var.get().strip()
        if not selected_port:
            messagebox.showinfo("PinOne Output Test", "Detect and select a PinOne board first.")
            return
        if serial is None:
            messagebox.showwarning("PinOne Output Test", "pyserial is missing in this runtime.")
            return

        def task():
            self.output_values = [0] * self.OUTPUT_COUNT
            try:
                with self._open_pinone_serial(selected_port) as ser_obj:
                    self._write_output_snapshot(ser_obj)
                self.log(f"PinOne outputs cleared via {selected_port}")
            finally:
                self.after(0, lambda: [self._set_output_button_active(i, False) for i in range(len(self.output_buttons))])

        self.app.run_async(task, on_error_message="PinOne output clear failed")

    def _test_all_outputs(self):
        selected_port = self.port_var.get().strip()
        if not selected_port:
            messagebox.showinfo("PinOne Output Test", "Detect and select a PinOne board first.")
            return
        if serial is None:
            messagebox.showwarning("PinOne Output Test", "pyserial is missing in this runtime.")
            return
        try:
            pulse_ms = max(20, int(str(self.pulse_ms_var.get()).strip() or "250"))
        except Exception:
            pulse_ms = 250

        def task():
            try:
                with self._open_pinone_serial(selected_port) as ser_obj:
                    self.output_values = [0] * self.OUTPUT_COUNT
                    self._write_output_snapshot(ser_obj)
                    for idx in range(self.OUTPUT_COUNT):
                        self.after(0, lambda n=idx: self._set_output_button_active(n, True))
                        self.output_values[idx] = 255
                        self._send_output_block(ser_obj, idx // 7)
                        self.log(f"PinOne output {idx + 1} ON via {selected_port}")
                        time.sleep(pulse_ms / 1000.0)
                        self.output_values[idx] = 0
                        self._send_output_block(ser_obj, idx // 7)
                        self.log(f"PinOne output {idx + 1} OFF via {selected_port}")
                        self.after(0, lambda n=idx: self._set_output_button_active(n, False))
                        time.sleep(0.03)
            finally:
                self.output_values = [0] * self.OUTPUT_COUNT
                self.after(0, lambda: [self._set_output_button_active(i, False) for i in range(len(self.output_buttons))])

        self.app.run_async(task, on_error_message="PinOne full output test failed")

    @staticmethod
    def _js_ioctl_byte(fd, op):
        buf = array("B", [0])
        fcntl.ioctl(fd, op, buf, True)
        return int(buf[0])

    def _open_pinone_joystick(self):
        if not sys.platform.startswith("linux"):
            raise RuntimeError("PinOne HID input test currently supports Linux only.")
        paths = self._refresh_joystick_options()
        path = next((item for item in paths if str(item).startswith("/dev/input/js")), "")
        if not path or not os.path.exists(path):
            raise RuntimeError("No Linux joystick device matched the PinOne controller.")
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        axes = self._js_ioctl_byte(fd, 0x80016A11)
        buttons = self._js_ioctl_byte(fd, 0x80016A12)
        return fd, path, axes, buttons

    def _open_pinone_event(self):
        if not sys.platform.startswith("linux"):
            raise RuntimeError("PinOne HID input test currently supports Linux only.")
        devices = self._collect_pinone_input_devices()
        matched = []
        for dev in devices:
            path = str(dev.get("path", "") or "").strip()
            sysfs_path = str(dev.get("sysfs_path", "") or "").lower()
            usb_key = str(dev.get("usb_key", "") or "")
            if not path.startswith("/dev/input/event"):
                continue
            if "0e8f:9207" in sysfs_path or "/3-4" in usb_key:
                matched.append(path)
        if not matched:
            paths = self._refresh_joystick_options()
            matched = [item for item in paths if str(item).startswith("/dev/input/event")]
        matched = [path for path in matched if os.path.exists(path)]
        if not matched:
            raise RuntimeError("No Linux event device matched the PinOne controller.")
        opened = []
        for path in matched:
            try:
                opened.append((os.open(path, os.O_RDONLY | os.O_NONBLOCK), path))
            except Exception:
                continue
        if not opened:
            raise RuntimeError("Failed to open any PinOne Linux event device.")
        return opened

    def _start_input_test(self):
        self._stop_input_test()
        port = self._pinone_output_port()
        if not port:
            self._detect_input_device()
            port = self._pinone_output_port()
            if not port:
                messagebox.showinfo("PinOne Input Test", "No PinOne serial input port is available.")
                if hasattr(self, "input_popup_status_var"):
                    self.input_popup_status_var.set("No PinOne serial input port available.")
                return
        self.js_button_values = [0] * max(32, self.INPUT_COUNT)
        self.input_open_requested = True
        js_error = None
        try:
            self.joystick_fd, js_path, _axes, js_buttons = self._open_pinone_joystick()
            self.log(f"PinOne joystick input ready: {js_path} ({js_buttons} button(s))")
        except Exception as exc:
            js_error = exc
            self.joystick_fd = None
        event_error = None
        try:
            opened_events = self._open_pinone_event()
            self.input_event_fds = [fd for fd, _path in opened_events]
            self.input_event_fd = self.input_event_fds[0] if self.input_event_fds else None
            self.input_event_paths = [path for _fd, path in opened_events]
            self.input_event_path = self.input_event_paths[0] if self.input_event_paths else ""
            self.log(f"PinOne event input ready: {', '.join(self.input_event_paths)}")
        except Exception as exc:
            event_error = exc
            self.input_event_fd = None
            self.input_event_fds = []
            self.input_event_path = ""
            self.input_event_paths = []
        self.input_status_var.set(f"Opening: {port}")
        if hasattr(self, "input_popup_status_var"):
            self.input_popup_status_var.set(f"Opening: {port}")
        if self.joystick_fd is None and self.input_event_fd is None:
            if js_error is not None:
                self.log(f"PinOne joystick open failed: {js_error}")
            if event_error is not None:
                self.log(f"PinOne event open failed: {event_error}")
        else:
            self._schedule_input_poll()

        def task():
            try:
                ser_obj = self._open_pinone_output_serial(port)
                self._send_pinone_admin(ser_obj, self.ADMIN_BUTTONS)
            except Exception as exc:
                def fail():
                    self.input_open_requested = False
                    self.input_serial = None
                    self.input_serial_port = ""
                    messagebox.showwarning("PinOne Input Test", f"Failed to open PinOne input serial port.\n\n{exc}")
                    if hasattr(self, "input_popup_status_var"):
                        self.input_popup_status_var.set(f"Open failed: {exc}")

                self.after(0, fail)
                return

            def start_reader():
                if not self.input_open_requested:
                    with contextlib.suppress(Exception):
                        ser_obj.close()
                    return
                self.input_serial = ser_obj
                self.input_serial_port = port
                self.input_reader_active = True
                self.input_status_var.set(f"Running: {port}")
                if hasattr(self, "input_popup_status_var"):
                    self.input_popup_status_var.set(f"Running: {port}")
                self.log(f"PinOne input test started on serial {port} (firmware button-state polling).")
                self.app.run_async(
                    lambda ser=ser_obj, p=port: self._pinone_input_reader(ser, p),
                    on_error_message="PinOne input reader failed",
                )

            self.after(0, start_reader)

        self.app.run_async(task, on_error_message="PinOne input test setup failed")

    def _stop_input_test(self):
        self.input_open_requested = False
        if self.joystick_poll_after is not None:
            with contextlib.suppress(Exception):
                self.after_cancel(self.joystick_poll_after)
        self.joystick_poll_after = None
        if self.joystick_fd is not None:
            with contextlib.suppress(Exception):
                os.close(self.joystick_fd)
        for fd in self.input_event_fds:
            with contextlib.suppress(Exception):
                os.close(fd)
        if self.input_serial is not None:
            with contextlib.suppress(Exception):
                self._send_pinone_admin(self.input_serial, self.ADMIN_OFF)
            with contextlib.suppress(Exception):
                self.input_serial.close()
        self.joystick_fd = None
        self.input_event_fd = None
        self.input_event_fds = []
        self.input_reader_active = False
        self.input_serial = None
        self.input_serial_port = ""
        self.input_event_path = ""
        self.input_event_paths = []
        self.input_event_button_map = {}
        self.input_status_var.set("Not running")
        if hasattr(self, "input_popup_status_var"):
            self.input_popup_status_var.set("Stopped.")
        self.js_button_values = [0] * self.INPUT_COUNT
        self._refresh_input_buttons()

    def _schedule_input_poll(self):
        self.joystick_poll_after = self.after(100, self._poll_input_states)

    def _poll_input_states(self):
        fd = self.joystick_fd
        changed = False
        while fd is not None:
            try:
                data = os.read(fd, 8)
            except BlockingIOError:
                break
            except Exception as exc:
                self.log(f"PinOne input read failed: {exc}")
                self._stop_input_test()
                return
            if not data or len(data) < 8:
                break
            _ts, value, ev_type, number = struct.unpack("IhBB", data)
            raw_ev_type = int(ev_type)
            if (raw_ev_type & 0x80) != 0:
                continue
            ev_type = raw_ev_type & 0x7F
            idx = int(number)
            if ev_type == 0x01:
                if idx >= len(self.js_button_values):
                    self.js_button_values.extend([0] * (idx + 1 - len(self.js_button_values)))
                self.js_button_values[idx] = 1 if int(value) else 0
                changed = True
        for event_fd in self.input_event_fds:
            event_struct = struct.Struct("@llHHi")
            while True:
                try:
                    data = os.read(event_fd, event_struct.size)
                except BlockingIOError:
                    break
                except Exception as exc:
                    self.log(f"PinOne event read failed: {exc}")
                    self._stop_input_test()
                    return
                if not data or len(data) < event_struct.size:
                    break
                _sec, _usec, ev_type, code, value = event_struct.unpack(data[: event_struct.size])
                if int(ev_type) != 0x01:
                    continue
                idx = self.input_event_button_map.get(int(code))
                if idx is None:
                    idx = len(self.input_event_button_map)
                    self.input_event_button_map[int(code)] = idx
                if idx >= len(self.js_button_values):
                    self.js_button_values.extend([0] * (idx + 1 - len(self.js_button_values)))
                self.js_button_values[idx] = 1 if int(value) else 0
                changed = True
        if changed:
            self._refresh_input_buttons()
        if self.joystick_fd is not None or self.input_event_fds:
            self._schedule_input_poll()

    def _refresh_input_buttons(self):
        for idx, btn in enumerate(self.input_buttons):
            state = 1 if idx < len(self.js_button_values) and self.js_button_values[idx] else 0
            btn.configure(text=f"Button {idx + 1:02d}: {'ON' if state else 'OFF'}")
            if state:
                btn.configure(bg="#14532d", disabledforeground="#dcfce7")
            else:
                btn.configure(bg="#d9d9d9", disabledforeground="#222222")

    def _open_url(self, url: str):
        try:
            webbrowser.open(url)
            self.log(f"Opened {url}")
        except Exception as exc:
            messagebox.showwarning("PinOne", f"Failed to open link.\n\n{exc}")


class AboutTab(BaseTab):
    title = "About"

    def __init__(self, master, app, **kwargs):
        super().__init__(master, app, **kwargs)
        self.about_image = None
        self.patreon_image = None

        hero = ttk.Frame(self)
        hero.pack(fill="x")

        preview_box = ttk.LabelFrame(hero, text="Preview", padding=6)
        preview_box.pack(side="left", anchor="n")
        self.preview_canvas = tk.Canvas(
            preview_box,
            width=280,
            height=170,
            bg="#20252b",
            highlightthickness=1,
            highlightbackground="#4c5562",
        )
        self.preview_canvas.pack()
        self._load_about_preview()

        info_box = ttk.LabelFrame(hero, text="Pincab Toolset", padding=12)
        info_box.pack(side="left", fill="both", expand=True, padx=(10, 0))
        ttk.Label(
            info_box,
            text=(
                "Pincab Toolset is an all-in-one utility for virtual pinball cabinets. "
                "Flash Wemos and Teensy firmware, detect and test LEDWiz/Pinscape Pico outputs, "
                "configure Sainsmart controllers, and generate cabinet.xml with visual previews. "
                "It includes USB diagnostics, per-port testing, input mapping helpers, and a clean "
                "fullscreen interface for fast setup and troubleshooting.\n\n"
                "Major Frenchy"
            ),
            justify="left",
            wraplength=700,
        ).pack(anchor="w")

        support_box = ttk.LabelFrame(self, text="Support", padding=12)
        support_box.pack(fill="both", expand=True, pady=(10, 0))
        ttk.Label(
            support_box,
            text="Support the project on Patreon:",
            justify="left",
        ).pack(anchor="w", pady=(0, 8))
        self._build_patreon_content(support_box)

    def _load_about_preview(self):
        c = self.preview_canvas
        c.delete("all")
        image_path = asset_path("about.png")
        if image_path.exists():
            try:
                image = tk.PhotoImage(file=str(image_path))
                width = max(image.width(), 1)
                height = max(image.height(), 1)
                scale = max((width + 319) // 320, (height + 189) // 190, 1)
                if scale > 1:
                    image = image.subsample(scale, scale)
                self.about_image = image
                c.create_image(160, 95, image=image)
                return
            except Exception:
                pass
        c.create_text(160, 95, text="About\nPincab Toolset", fill="#f0f3f7", font=("TkDefaultFont", 14, "bold"))

    def _build_patreon_content(self, parent):
        image_path = asset_path("mfpatreon.png")
        if image_path.exists():
            with contextlib.suppress(Exception):
                image = tk.PhotoImage(file=str(image_path))
                width = max(image.width(), 1)
                scale = max((width + 419) // 420, 1)
                if scale > 1:
                    image = image.subsample(scale, scale)
                self.patreon_image = image
                lbl = ttk.Label(parent, image=image, cursor="hand2")
                lbl.pack(anchor="center", pady=(0, 10))
                lbl.bind("<Button-1>", lambda _e: self._open_patreon())
                return
        ttk.Button(parent, text="Open Patreon", command=self._open_patreon).pack(anchor="center")

    def _open_patreon(self):
        try:
            webbrowser.open("https://patreon.com/vpchat")
            self.log("Opened patreon.com/vpchat.")
        except Exception as exc:
            messagebox.showwarning("About", f"Failed to open Patreon link.\n\n{exc}")


def build_tabs(notebook, app):
    tabs = [
        WemosTab(notebook, app),
        TeensyTab(notebook, app),
        LEDWizTab(notebook, app),
        PinscapeTab(notebook, app),
        PicoTab(notebook, app),
        PinOneTab(notebook, app),
        ArnozTab(notebook, app),
        SainsmartTab(notebook, app),
        CabinetConfiguratorTab(notebook, app),
        AboutTab(notebook, app),
    ]
    for tab in tabs:
        notebook.add(tab, text=tab.title)
    return tabs
