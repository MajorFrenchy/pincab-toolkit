#!/usr/bin/env python3
"""
DudesCab diagnostic tool (focused, verbose, C#-style framing).

This utility is meant to troubleshoot DudesCab output triggering without
the mixed/fallback behavior of larger tools.
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
import time
from dataclasses import dataclass
from typing import Iterable, List, Optional, Sequence, Tuple


def _now() -> str:
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def log(msg: str) -> None:
    print(f"{_now()} {msg}", flush=True)


def hexs(data: Sequence[int]) -> str:
    return " ".join(f"{int(b) & 0xFF:02X}" for b in data)


def parse_int(text: str) -> int:
    t = str(text).strip().lower()
    if t.startswith("0x"):
        return int(t, 16)
    return int(t, 10)


@dataclass
class HidDeviceInfo:
    path: bytes
    vendor_id: int
    product_id: int
    serial_number: str
    manufacturer_string: str
    product_string: str
    interface_number: int

    @property
    def role(self) -> str:
        p = (self.product_string or "").strip().lower()
        if p == "dudescab outputs":
            return "outputs"
        if p == "dudescab outputs mx":
            return "mx"
        # On macOS, firmware may expose generic product string "DudesCab"
        # across multiple interfaces. Heuristic from observed interface layout.
        if p == "dudescab":
            if self.interface_number == 3:
                return "outputs"
            if self.interface_number == 5:
                return "mx"
            return "generic"
        return "other"


class DudesCabProtocol:
    # C# enums from DirectOutput/Cab/Out/DudesCab/DudesCab.cs
    RID_OUTPUTS = 3
    RID_OUTPUTS_MX = 5

    CMD_HANDSHAKE = 1
    CMD_SETADMIN = 2
    CMD_VERSION = 3
    CMD_GETSTATUS = 4
    CMD_FORCELOGLEVEL = 5
    CMD_RESETCARD = 6
    CMD_SETPROFILING = 7
    CMD_GETPROFILING = 8
    CMD_RT_MAX = 100

    CMD_PWM_GETINFOS = 100
    CMD_PWM_ALLOFF = 101
    CMD_PWM_OUTPUTS = 102

    # Older protocol mappings (firmware < 1.9.0)
    CMD_OLD_VERSION = 2
    CMD_PWM_OLD_GETINFOS = 3
    CMD_PWM_OLD_ALLOFF = 4
    CMD_PWM_OLD_OUTPUTS = 5

    NEW_PROTOCOL_MIN_FW = (1, 9, 0)

    @staticmethod
    def fw_tuple(version_payload: bytes) -> Tuple[int, int, int]:
        if len(version_payload) >= 3:
            return int(version_payload[0]), int(version_payload[1]), int(version_payload[2])
        return 0, 0, 0

    @classmethod
    def is_new_protocol(cls, fw: Tuple[int, int, int]) -> bool:
        return fw >= cls.NEW_PROTOCOL_MIN_FW

    @classmethod
    def remap_outgoing_common(cls, cmd: int, fw: Tuple[int, int, int]) -> int:
        if not cls.is_new_protocol(fw):
            if cmd == cls.CMD_VERSION:
                return cls.CMD_OLD_VERSION
        return cmd

    @classmethod
    def remap_outgoing_pwm(cls, cmd: int, fw: Tuple[int, int, int]) -> int:
        if not cls.is_new_protocol(fw):
            if cmd == cls.CMD_PWM_GETINFOS:
                return cls.CMD_PWM_OLD_GETINFOS
            if cmd == cls.CMD_PWM_ALLOFF:
                return cls.CMD_PWM_OLD_ALLOFF
            if cmd == cls.CMD_PWM_OUTPUTS:
                return cls.CMD_PWM_OLD_OUTPUTS
        return cmd

    @classmethod
    def remap_incoming(cls, cmd: int, fw: Tuple[int, int, int]) -> int:
        # C# RemapIncomingCommand() returns remapped expected command.
        if not cls.is_new_protocol(fw):
            if cmd == cls.CMD_VERSION:
                return cls.CMD_OLD_VERSION
            if cmd == cls.CMD_PWM_GETINFOS:
                return cls.CMD_PWM_OLD_GETINFOS
            if cmd == cls.CMD_PWM_ALLOFF:
                return cls.CMD_PWM_OLD_ALLOFF
            if cmd == cls.CMD_PWM_OUTPUTS:
                return cls.CMD_PWM_OLD_OUTPUTS
        return cmd


class DudesCabHidSession:
    def __init__(
        self,
        hid_mod,
        devinfo: HidDeviceInfo,
        report_size: int = 64,
        read_timeout_ms: int = 1500,
        accept_any_rx_rid: bool = True,
    ) -> None:
        self.hid = hid_mod
        self.devinfo = devinfo
        self.report_size = int(report_size)
        self.read_timeout_ms = int(read_timeout_ms)
        self.accept_any_rx_rid = bool(accept_any_rx_rid)
        self.dev = None
        self.fw = (0, 0, 0)
        self.protocol = DudesCabProtocol()

    def open(self) -> None:
        self.dev = self.hid.device()
        self.dev.open_path(self.devinfo.path)
        self.dev.set_nonblocking(0)
        log(
            "HID open ok: "
            + f"path={self.devinfo.path!r} "
            + f"vid=0x{self.devinfo.vendor_id:04x} pid=0x{self.devinfo.product_id:04x} "
            + f"product='{self.devinfo.product_string}' iface={self.devinfo.interface_number}"
        )

    def close(self) -> None:
        if self.dev is not None:
            try:
                self.dev.close()
            except Exception:
                pass
            self.dev = None

    def _build_frames(self, rid: int, cmd: int, payload: bytes) -> List[bytes]:
        # C# SendCommand framing:
        # [RID, CMD, partIndex, partCount, partLen, payload-part]
        # split by (OutputReportByteLength - 5)
        part_size = max(1, self.report_size - 5)
        total = len(payload)
        part_count = (total // part_size) + 1
        frames: List[bytes] = []
        rest = payload
        for i in range(part_count):
            this_len = min(len(rest), part_size)
            frame = bytes(
                [
                    rid & 0xFF,
                    cmd & 0xFF,
                    i & 0xFF,
                    part_count & 0xFF,
                    this_len & 0xFF,
                ]
            ) + rest[:this_len]
            rest = rest[this_len:]
            if len(frame) < self.report_size:
                frame += b"\x00" * (self.report_size - len(frame))
            frames.append(frame)
        return frames

    def send_command(
        self,
        rid: int,
        cmd: int,
        payload: bytes = b"",
        read_reply: bool = False,
        read_expected_cmd: Optional[int] = None,
        read_timeout_sec: float = 10.0,
    ) -> Optional[bytes]:
        frames = self._build_frames(rid, cmd, payload)
        for n, frame in enumerate(frames):
            log(
                "HID TX "
                + f"rid={rid} cmd={cmd} part={n}/{len(frames)} "
                + f"len={len(frame)} bytes=[{hexs(frame)}]"
            )
            wrote = self.dev.write(frame)  # includes report-id byte in frame[0]
            if wrote <= 0:
                raise RuntimeError(f"HID write failed for cmd={cmd}, part={n}")

        if not read_reply:
            return None
        # Accept both direct and remapped expected command IDs. This is important
        # during early probing when firmware version might not be known yet.
        expected_base = cmd if read_expected_cmd is None else int(read_expected_cmd) & 0xFF
        expected_remap = self.protocol.remap_incoming(expected_base, self.fw)
        expected_cmds = {expected_base & 0xFF, expected_remap & 0xFF}
        return self.read_reply_for_command(rid=rid, expected_cmds=expected_cmds, timeout_sec=read_timeout_sec)

    def read_reply_for_command(self, rid: int, expected_cmds: Iterable[int], timeout_sec: float = 10.0) -> bytes:
        expected_set = {int(x) & 0xFF for x in expected_cmds}
        deadline = time.time() + max(0.1, timeout_sec)
        assembled = b""
        current_cmd = None
        expected_parts = None
        while time.time() < deadline:
            data = self.dev.read(self.report_size, self.read_timeout_ms)
            if not data:
                continue
            raw = bytes(data)
            log(f"HID RX raw len={len(raw)} bytes=[{hexs(raw)}]")
            if len(raw) < 5:
                continue
            in_rid = raw[0]
            in_cmd = raw[1]
            part_idx = raw[2]
            part_count = raw[3]
            part_len = raw[4]
            if in_rid != (rid & 0xFF):
                if not self.accept_any_rx_rid:
                    continue
                log(
                    f"HID RX rid mismatch: expected={rid & 0xFF} got={in_rid}. "
                    + "Accepting in diag mode."
                )
            if in_cmd not in expected_set:
                continue
            if part_len > len(raw) - 5:
                part_len = max(0, len(raw) - 5)
            part_payload = raw[5 : 5 + part_len]
            if part_idx == 0:
                assembled = raw[: 5 + part_len]
                current_cmd = in_cmd
                expected_parts = part_count
            elif current_cmd == in_cmd:
                assembled += part_payload
            if expected_parts is not None and part_idx == expected_parts - 1:
                log(f"HID RX assembled cmd={in_cmd} len={len(assembled)} bytes=[{hexs(assembled)}]")
                return assembled
        exp_text = ",".join(str(x) for x in sorted(expected_set))
        raise TimeoutError(f"Timed out waiting for reply cmd in {{{exp_text}}} rid={rid}")

    def handshake_and_probe(self, rid: int) -> None:
        # Handshake
        rep = self.send_command(
            rid=rid,
            cmd=self.protocol.CMD_HANDSHAKE,
            payload=b"",
            read_reply=True,
            read_expected_cmd=self.protocol.CMD_HANDSHAKE,
        )
        hs_payload = rep[5:] if rep and len(rep) > 5 else b""
        text = hs_payload.decode("utf-8", errors="replace").rstrip("\x00")
        log(f"Handshake payload='{text}'")

        # Version
        rep = self.send_command(
            rid=rid,
            cmd=self.protocol.CMD_VERSION,
            payload=b"",
            read_reply=True,
            read_expected_cmd=self.protocol.CMD_VERSION,
        )
        v_payload = rep[5:] if rep and len(rep) > 5 else b""
        self.fw = self.protocol.fw_tuple(v_payload)
        log(f"Version payload=[{','.join(str(b) for b in v_payload)}] fw={self.fw}")

        # MonitorStatus (cmd=9, payload [1]) matches what you observed in Windows logs.
        with _suppress_log_exceptions("MonitorStatus readback"):
            self.send_command(
                rid=rid,
                cmd=self.protocol.CMD_GETPROFILING,
                payload=bytes([1]),
                read_reply=False,
            )

        # PWM GetInfos (100)
        pwm_getinfos_cmd = self.protocol.remap_outgoing_pwm(self.protocol.CMD_PWM_GETINFOS, self.fw)
        rep = self.send_command(
            rid=rid,
            cmd=pwm_getinfos_cmd,
            payload=b"",
            read_reply=True,
            read_expected_cmd=self.protocol.CMD_PWM_GETINFOS,
        )
        payload = rep[5:] if rep and len(rep) > 5 else b""
        log(f"PWM GetInfos payload=[{','.join(str(b) for b in payload)}]")

    def pwm_mask_pulse(
        self,
        rid: int,
        ext: int,
        b1: int,
        b2: int,
        on_value: int,
        off_value: int,
        pulse_ms: int,
        extra_cmds: Iterable[int],
    ) -> None:
        on_payload = bytes([ext & 0xFF, b1 & 0xFF, b2 & 0xFF, on_value & 0xFF])
        off_payload = bytes([ext & 0xFF, b1 & 0xFF, b2 & 0xFF, off_value & 0xFF])
        cmd_list = [self.protocol.CMD_PWM_OUTPUTS] + [int(c) & 0xFF for c in extra_cmds]
        for base_cmd in cmd_list:
            mapped = self.protocol.remap_outgoing_pwm(base_cmd, self.fw)
            log(f"PWM ON cmd={base_cmd}->{mapped} payload={[int(x) for x in on_payload]}")
            self.send_command(rid=rid, cmd=mapped, payload=on_payload, read_reply=False)
        time.sleep(max(0.02, pulse_ms / 1000.0))
        for base_cmd in cmd_list:
            mapped = self.protocol.remap_outgoing_pwm(base_cmd, self.fw)
            log(f"PWM OFF cmd={base_cmd}->{mapped} payload={[int(x) for x in off_payload]}")
            self.send_command(rid=rid, cmd=mapped, payload=off_payload, read_reply=False)


class _suppress_log_exceptions:
    def __init__(self, label: str) -> None:
        self.label = label

    def __enter__(self):
        return None

    def __exit__(self, exc_type, exc, tb):
        if exc is not None:
            log(f"{self.label} warning: {exc}")
            return True
        return False


def load_hid_module():
    try:
        import hid  # type: ignore

        return hid
    except Exception as e:
        raise RuntimeError(
            "Python hidapi module is required. Install with: pip install hidapi"
        ) from e


def load_serial_modules():
    try:
        import serial  # type: ignore
        from serial.tools import list_ports  # type: ignore

        return serial, list_ports
    except Exception as e:
        raise RuntimeError(
            "pyserial is required for serial mode. Install with: pip install pyserial"
        ) from e


def list_dudescab_hid(hid_mod) -> List[HidDeviceInfo]:
    out: List[HidDeviceInfo] = []
    for d in hid_mod.enumerate():
        pstr = (d.get("product_string") or "").strip()
        vid = int(d.get("vendor_id", 0))
        pid = int(d.get("product_id", 0))
        p_low = pstr.lower()
        # Strict names used on Windows:
        # - DudesCab Outputs
        # - DudesCab Outputs MX
        # macOS may expose generic product string "DudesCab" only.
        is_named = pstr in ("DudesCab Outputs", "DudesCab Outputs MX")
        is_generic_dudescab = (vid, pid) == (0x2E8A, 0x106F) and p_low == "dudescab"
        if not (is_named or is_generic_dudescab):
            continue
        out.append(
            HidDeviceInfo(
                path=d.get("path", b""),
                vendor_id=vid,
                product_id=pid,
                serial_number=d.get("serial_number", "") or "",
                manufacturer_string=d.get("manufacturer_string", "") or "",
                product_string=pstr,
                interface_number=int(d.get("interface_number", -1)),
            )
        )
    # Stable ordering helps repeatable index selection.
    out.sort(
        key=lambda d: (
            0 if d.role == "outputs" else (1 if d.role == "mx" else 2),
            d.interface_number,
            d.path,
        )
    )
    return out


def list_serial_candidates(list_ports_mod) -> List[str]:
    ports = []
    for p in list_ports_mod.comports():
        dev = getattr(p, "device", "") or ""
        if not dev:
            continue
        txt = f"{getattr(p, 'description', '')} {getattr(p, 'manufacturer', '')} {getattr(p, 'hwid', '')}".lower()
        if "usbmodem" in dev.lower() or "dudescab" in txt or "arnoz" in txt or "rp2040" in txt:
            ports.append(dev)
    return ports


def run_serial_pulse(
    serial_mod,
    port: str,
    baud: int,
    rid: int,
    ext: int,
    b1: int,
    b2: int,
    on_value: int,
    off_value: int,
    pulse_ms: int,
    include_old_style_parts: bool,
    extra_cmds: Iterable[int],
) -> None:
    # C# framing equivalent over serial bridge:
    # [rid, cmd, partIndex, partCount, len, payload]
    def send_one(ser, cmd: int, payload: bytes) -> None:
        part_pairs = [(0, 1)]
        if include_old_style_parts:
            part_pairs.append((1, 0))
        for pi, pc in part_pairs:
            frame = bytes([rid & 0xFF, cmd & 0xFF, pi & 0xFF, pc & 0xFF, len(payload) & 0xFF]) + payload
            log(f"SER TX port={port} baud={baud} cmd={cmd} rid={rid} bytes=[{hexs(frame)}]")
            ser.write(frame)
            ser.flush()

    on_payload = bytes([ext & 0xFF, b1 & 0xFF, b2 & 0xFF, on_value & 0xFF])
    off_payload = bytes([ext & 0xFF, b1 & 0xFF, b2 & 0xFF, off_value & 0xFF])
    cmd_list = [DudesCabProtocol.CMD_PWM_OUTPUTS] + [int(c) & 0xFF for c in extra_cmds]

    with serial_mod.Serial(port=port, baudrate=baud, timeout=0.05, write_timeout=2.0) as ser:
        log(f"SER open ok: {port} @ {baud}")
        for cmd in (DudesCabProtocol.CMD_SETADMIN, DudesCabProtocol.CMD_HANDSHAKE, DudesCabProtocol.CMD_VERSION, 9, 100, 101):
            payload = bytes([1]) if cmd in (DudesCabProtocol.CMD_SETADMIN, 9) else b""
            send_one(ser, cmd, payload)
        for cmd in cmd_list:
            send_one(ser, cmd, on_payload)
        time.sleep(max(0.02, pulse_ms / 1000.0))
        for cmd in cmd_list:
            send_one(ser, cmd, off_payload)
        time.sleep(0.1)
        rx = ser.read(4096)
        if rx:
            log(f"SER RX bytes=[{hexs(rx)}]")
        else:
            log("SER RX none")


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="DudesCab focused diagnostic utility")
    p.add_argument("--transport", choices=("hid", "serial"), default="hid")
    p.add_argument("--list", action="store_true", help="List available candidate devices and exit")
    p.add_argument("--hid-index", type=int, default=0, help="Index from --list results for HID mode")
    p.add_argument("--iface", type=int, default=-1, help="Select HID device by interface number (overrides --hid-index)")
    p.add_argument("--serial-port", default="", help="Serial port (e.g. /dev/cu.usbmodem2101)")
    p.add_argument("--baud", type=int, default=115200)
    p.add_argument("--rid", type=int, default=3, help="RID (3=Outputs, 5=Outputs MX)")
    p.add_argument("--report-size", type=int, default=64, help="HID report size in bytes")
    p.add_argument("--ext", type=parse_int, default=1)
    p.add_argument("--b1", type=parse_int, default=0)
    p.add_argument("--b2", type=parse_int, default=128)
    p.add_argument("--on", type=parse_int, default=255)
    p.add_argument("--off", type=parse_int, default=0)
    p.add_argument("--pulse-ms", type=int, default=300)
    p.add_argument(
        "--extra-cmd",
        action="append",
        default=[],
        help="Additional PWM-like command(s) to send after 102 (ex: --extra-cmd 5 --extra-cmd 115)",
    )
    p.add_argument(
        "--serial-old-style-parts",
        action="store_true",
        help="In serial mode also send extra variant with partIndex=1 partCount=0 (legacy experimentation).",
    )
    p.add_argument(
        "--no-probe",
        action="store_true",
        help="Skip HID handshake/version/getinfos before pulse.",
    )
    p.add_argument(
        "--strict-rx-rid",
        action="store_true",
        help="Require reply RID to match TX RID exactly (C#-strict). Default diag mode accepts RID mismatch.",
    )
    return p


def main(argv: Sequence[str]) -> int:
    args = build_arg_parser().parse_args(argv)
    extra_cmds = [parse_int(c) for c in args.extra_cmd]

    if args.transport == "hid":
        hid_mod = load_hid_module()
        devices = list_dudescab_hid(hid_mod)
        if args.list:
            if not devices:
                log("No DudesCab HID devices found.")
                return 0
            for i, d in enumerate(devices):
                suggested_rid = 3 if d.role == "outputs" else (5 if d.role == "mx" else args.rid)
                log(
                    f"[{i}] role={d.role} path={d.path!r} "
                    + f"vid=0x{d.vendor_id:04x} pid=0x{d.product_id:04x} "
                    + f"serial='{d.serial_number}' iface={d.interface_number} "
                    + f"product='{d.product_string}'"
                    + f" suggested_rid={suggested_rid}"
                )
            return 0
        if not devices:
            log("No DudesCab HID devices found. Try --list to confirm.")
            return 2
        info = None
        if args.iface >= 0:
            for d in devices:
                if d.interface_number == args.iface:
                    info = d
                    break
            if info is None:
                log(f"No HID candidate found for --iface {args.iface}.")
                return 2
        else:
            if args.hid_index < 0 or args.hid_index >= len(devices):
                log(f"Invalid --hid-index {args.hid_index}; found {len(devices)} device(s).")
                return 2
            info = devices[args.hid_index]
        sess = DudesCabHidSession(
            hid_mod=hid_mod,
            devinfo=info,
            report_size=args.report_size,
            accept_any_rx_rid=not args.strict_rx_rid,
        )
        try:
            sess.open()
            if not args.no_probe:
                sess.handshake_and_probe(rid=args.rid)
            sess.pwm_mask_pulse(
                rid=args.rid,
                ext=args.ext,
                b1=args.b1,
                b2=args.b2,
                on_value=args.on,
                off_value=args.off,
                pulse_ms=args.pulse_ms,
                extra_cmds=extra_cmds,
            )
            log("Done.")
            return 0
        finally:
            sess.close()

    serial_mod, list_ports_mod = load_serial_modules()
    if args.list:
        cands = list_serial_candidates(list_ports_mod)
        if cands:
            for i, p in enumerate(cands):
                log(f"[{i}] {p}")
        else:
            log("No likely DudesCab serial ports found.")
        return 0

    port = args.serial_port.strip()
    if not port:
        cands = list_serial_candidates(list_ports_mod)
        if not cands:
            log("No serial candidates found. Pass --serial-port explicitly.")
            return 2
        port = cands[0]
        log(f"Auto-selected serial port: {port}")

    run_serial_pulse(
        serial_mod=serial_mod,
        port=port,
        baud=args.baud,
        rid=args.rid,
        ext=args.ext,
        b1=args.b1,
        b2=args.b2,
        on_value=args.on,
        off_value=args.off,
        pulse_ms=args.pulse_ms,
        include_old_style_parts=args.serial_old_style_parts,
        extra_cmds=extra_cmds,
    )
    log("Done.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
