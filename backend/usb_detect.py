"""Zero-dependency native USB smartphone auto-detection for STATION M (Windows, macOS, Linux).

Detects connected smartphones WITHOUT Developer Mode or USB Debugging:
  - Apple iPhone / iPad: pure-Python TCP usbmuxd (127.0.0.1:27015) -> unauthenticated lockdownd
    GetValue (zero 'Trust' tap required) + Recovery/DFU CPID+BDID fallback.
  - Samsung Galaxy: Windows SetupAPI BusReportedDeviceDesc/WPD + pure-ctypes kernel32 COM
    AT+DEVCONINFO probe strictly scoped to Samsung USB Modems (VID_04E8).
  - Xiaomi / Redmi / Poco / Pixel / Honor / Oppo / OnePlus / Motorola: Windows SetupAPI
    DEVPKEY_Device_BusReportedDeviceDesc + WPD FriendlyName + optional Fastboot getvar product.

Engineered for <600ms detection latency, <15ms idle topology scan, zero unsigned binaries
(Windows Device Guard safe), and immediate handle/socket cleanup.
"""

from __future__ import annotations

import asyncio
import ctypes
import os
import plistlib
import re
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from backend.model_codes import (
    USB_VENDOR_IDS,
    ResolvedModel,
    resolve_apple_recovery,
    resolve_model_code,
    resolve_usb_vendor,
)


# ─── Data Structures ──────────────────────────────────────────────────────────

@dataclass
class RawUsbNode:
    """Single OS-level USB/WPD/Modem interface belonging to a smartphone vendor."""

    instance_id: str
    vid: str
    pid: str
    serial: str = ""
    friendly_name: str = ""
    device_desc: str = ""
    bus_reported_desc: str = ""
    com_port: str = ""
    device_class: str = ""


@dataclass
class DetectedUsbDevice:
    """Normalized smartphone record pushed to the STATION M frontend."""

    device_key: str
    status: str  # "resolved" | "brand_only" | "recovery" | "fastboot"
    brand: str
    model: str
    raw_code: str = ""
    os_version: str = ""
    connection_method: str = ""
    confidence: str = "exact"  # "exact" | "brand_only"
    hint_fr: str = ""
    detected_at: float = field(default_factory=time.time)
    probe_ms: int = 0
    vid: str = ""
    pid: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_key": self.device_key,
            "status": self.status,
            "brand": self.brand,
            "model": self.model,
            "raw_code": self.raw_code,
            "os_version": self.os_version,
            "connection_method": self.connection_method,
            "confidence": self.confidence,
            "hint_fr": self.hint_fr,
            "detected_at": round(self.detected_at, 3),
            "probe_ms": self.probe_ms,
            "vid": self.vid,
            "pid": self.pid,
        }


# ─── Apple usbmuxd + unauthenticated lockdownd Probe (Pure Python) ────────────

_USBMUX_VERSION_PLIST = 1
_USBMUX_MSG_PLIST = 8
_LOCKDOWN_PORT_HOST = 62078
_LOCKDOWN_PORT_NET = socket.htons(_LOCKDOWN_PORT_HOST)  # 32498 (0x7EF2)


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("Unexpected EOF from usbmuxd/lockdownd")
        buf.extend(chunk)
    return bytes(buf)


def _mux_send_plist(sock: socket.socket, payload: dict[str, Any], tag: int) -> None:
    body = plistlib.dumps(payload, fmt=plistlib.FMT_XML)
    header = struct.pack("<IIII", 16 + len(body), _USBMUX_VERSION_PLIST, _USBMUX_MSG_PLIST, tag)
    sock.sendall(header + body)


def _mux_recv_plist(sock: socket.socket) -> dict[str, Any]:
    hdr = _recv_exact(sock, 16)
    length, _ver, _msg, _tag = struct.unpack("<IIII", hdr)
    if length < 16 or length > 2_000_000:
        raise ValueError(f"Invalid usbmuxd packet length: {length}")
    body = _recv_exact(sock, length - 16)
    parsed = plistlib.loads(body)
    return parsed if isinstance(parsed, dict) else {}


def _lockdown_send(sock: socket.socket, payload: dict[str, Any]) -> None:
    body = plistlib.dumps(payload, fmt=plistlib.FMT_XML)
    sock.sendall(struct.pack(">I", len(body)) + body)


def _lockdown_recv(sock: socket.socket) -> dict[str, Any]:
    raw_len = _recv_exact(sock, 4)
    (length,) = struct.unpack(">I", raw_len)
    if length <= 0 or length > 2_000_000:
        raise ValueError(f"Invalid lockdownd plist length: {length}")
    body = _recv_exact(sock, length)
    parsed = plistlib.loads(body)
    return parsed if isinstance(parsed, dict) else {}


def _open_usbmux_socket(
    address: tuple[str, int] | str | None = None,
    timeout: float = 0.6,
) -> socket.socket:
    if address is None:
        if sys.platform == "win32":
            address = ("127.0.0.1", 27015)
        else:
            address = "/var/run/usbmuxd"

    if isinstance(address, tuple):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    else:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)  # type: ignore[attr-defined]
    sock.settimeout(timeout)
    try:
        sock.connect(address)
    except Exception:
        try:
            sock.close()
        except Exception:
            pass
        raise
    return sock


def probe_apple_usbmuxd(
    *,
    address: tuple[str, int] | str | None = None,
    timeout: float = 0.6,
) -> tuple[list[dict[str, Any]], bool]:
    """Query Apple usbmuxd + unauthenticated lockdownd GetValue (no Trust/pairing needed).

    Returns (devices_list, usbmuxd_reachable).
    Each entry contains: udid, product_type, hardware_model, product_version, device_class, product_id.
    """
    tag = 1
    sock: socket.socket | None = None
    try:
        sock = _open_usbmux_socket(address=address, timeout=timeout)
        _mux_send_plist(
            sock,
            {
                "MessageType": "ListDevices",
                "ClientVersionString": "station-m-usb",
                "ProgName": "station-m",
            },
            tag,
        )
        resp = _mux_recv_plist(sock)
    except OSError:
        return [], False
    except Exception:
        return [], True
    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass

    raw_list = resp.get("DeviceList") or []
    results: list[dict[str, Any]] = []
    for entry in raw_list:
        if not isinstance(entry, dict):
            continue
        props = entry.get("Properties") if isinstance(entry.get("Properties"), dict) else {}
        conn_type = str(props.get("ConnectionType") or "USB")
        if conn_type.upper() != "USB":
            continue
        dev_id = entry.get("DeviceID") or props.get("DeviceID")
        udid = str(props.get("SerialNumber") or "")
        pid_int = props.get("ProductID")
        pid_hex = f"{int(pid_int):04X}" if isinstance(pid_int, int) else ""
        if not dev_id:
            continue

        info: dict[str, Any] = {
            "udid": udid,
            "product_id": pid_hex,
            "product_type": "",
            "hardware_model": "",
            "product_version": "",
            "device_class": "",
        }
        # Connect to lockdownd (port 62078 -> network byte order 32498) and read public keys without pairing
        lsock: socket.socket | None = None
        try:
            tag += 1
            lsock = _open_usbmux_socket(address=address, timeout=timeout)
            _mux_send_plist(
                lsock,
                {
                    "MessageType": "Connect",
                    "DeviceID": int(dev_id),
                    "PortNumber": _LOCKDOWN_PORT_NET,
                    "ClientVersionString": "station-m-usb",
                    "ProgName": "station-m",
                },
                tag,
            )
            c_resp = _mux_recv_plist(lsock)
            if c_resp.get("MessageType") == "Result" and int(c_resp.get("Number", -1)) == 0:
                # 1. Try bulk unauthenticated GetValue first (fast single round-trip)
                _lockdown_send(lsock, {"Label": "station-m", "Request": "GetValue"})
                val_resp = _lockdown_recv(lsock)
                val_dict = val_resp.get("Value") if isinstance(val_resp.get("Value"), dict) else {}
                if val_dict:
                    info["product_type"] = str(val_dict.get("ProductType") or "")
                    info["hardware_model"] = str(val_dict.get("HardwareModel") or "")
                    info["product_version"] = str(val_dict.get("ProductVersion") or "")
                    info["device_class"] = str(val_dict.get("DeviceClass") or "")
                else:
                    # 2. Fallback: request individual unauthenticated keys explicitly
                    for key, field_name in (
                        ("ProductType", "product_type"),
                        ("HardwareModel", "hardware_model"),
                        ("ProductVersion", "product_version"),
                        ("DeviceClass", "device_class"),
                    ):
                        _lockdown_send(lsock, {"Label": "station-m", "Request": "GetValue", "Key": key})
                        kr = _lockdown_recv(lsock)
                        if kr.get("Value"):
                            info[field_name] = str(kr["Value"])
        except Exception:
            pass
        finally:
            if lsock is not None:
                try:
                    lsock.close()
                except Exception:
                    pass

        results.append(info)

    return results, True


# ─── Samsung AT+DEVCONINFO Modem Probe (Pure ctypes kernel32, Zero pyserial) ──

_AT_MN_RE = re.compile(r"MN\(([^)\r\n]+)\)", re.IGNORECASE)
_AT_VER_RE = re.compile(r"VER\(([^)\r\n]+)\)", re.IGNORECASE)
_AT_SM_LINE_RE = re.compile(r"\b(SM-[SAGFN]\d{3}[A-Z0-9/]{1,5})\b", re.IGNORECASE)
_COM_PORT_RE = re.compile(r"\b(COM\d{1,3})\b", re.IGNORECASE)

_COM_PORT_LOCKS: dict[str, threading.Lock] = {}
_COM_LOCKS_GUARD = threading.Lock()


def _get_com_lock(com_port: str) -> threading.Lock:
    key = com_port.upper()
    with _COM_LOCKS_GUARD:
        lock = _COM_PORT_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _COM_PORT_LOCKS[key] = lock
        return lock


def parse_samsung_at_response(raw_text: str) -> dict[str, str]:
    """Parse Samsung AT+DEVCONINFO / AT+CGMM response text into model_code & firmware."""
    text = raw_text or ""
    out: dict[str, str] = {}
    m_mn = _AT_MN_RE.search(text)
    if m_mn:
        out["model_code"] = m_mn.group(1).strip().upper()
    else:
        m_sm = _AT_SM_LINE_RE.search(text)
        if m_sm:
            out["model_code"] = m_sm.group(1).strip().upper()
    m_ver = _AT_VER_RE.search(text)
    if m_ver:
        out["firmware"] = m_ver.group(1).strip()
    return out


def probe_samsung_com_port(com_port: str, timeout_ms: int = 350) -> dict[str, str]:
    """Send AT+DEVCONINFO over a verified Samsung USB Modem COM port using native Windows kernel32."""
    if sys.platform != "win32":
        return {}
    clean_port = (com_port or "").strip().upper()
    if not re.match(r"^COM\d{1,3}$", clean_port):
        return {}

    lock = _get_com_lock(clean_port)
    if not lock.acquire(timeout=0.5):
        return {}

    handle = None
    try:
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        class COMMTIMEOUTS(ctypes.Structure):
            _fields_ = [
                ("ReadIntervalTimeout", wintypes.DWORD),
                ("ReadTotalTimeoutMultiplier", wintypes.DWORD),
                ("ReadTotalTimeoutConstant", wintypes.DWORD),
                ("WriteTotalTimeoutMultiplier", wintypes.DWORD),
                ("WriteTotalTimeoutConstant", wintypes.DWORD),
            ]

        kernel32.CreateFileW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        ]
        kernel32.CreateFileW.restype = wintypes.HANDLE
        kernel32.SetCommTimeouts.argtypes = [wintypes.HANDLE, ctypes.POINTER(COMMTIMEOUTS)]
        kernel32.SetCommTimeouts.restype = wintypes.BOOL
        kernel32.PurgeComm.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.PurgeComm.restype = wintypes.BOOL
        kernel32.WriteFile.argtypes = [
            wintypes.HANDLE,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.c_void_p,
        ]
        kernel32.WriteFile.restype = wintypes.BOOL
        kernel32.ReadFile.argtypes = [
            wintypes.HANDLE,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.c_void_p,
        ]
        kernel32.ReadFile.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        GENERIC_READ = 0x80000000
        GENERIC_WRITE = 0x40000000
        OPEN_EXISTING = 3
        INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
        PURGE_ALL = 0x000F

        handle = kernel32.CreateFileW(
            f"\\\\.\\{clean_port}",
            GENERIC_READ | GENERIC_WRITE,
            0,
            None,
            OPEN_EXISTING,
            0,
            None,
        )
        if not handle or handle == INVALID_HANDLE_VALUE:
            handle = None
            return {}

        timeouts = COMMTIMEOUTS(
            ReadIntervalTimeout=50,
            ReadTotalTimeoutMultiplier=10,
            ReadTotalTimeoutConstant=max(150, int(timeout_ms)),
            WriteTotalTimeoutMultiplier=10,
            WriteTotalTimeoutConstant=200,
        )
        kernel32.SetCommTimeouts(handle, ctypes.byref(timeouts))
        kernel32.PurgeComm(handle, PURGE_ALL)

        def _tx_rx(cmd: bytes) -> str:
            written = wintypes.DWORD(0)
            ok_w = kernel32.WriteFile(handle, cmd, len(cmd), ctypes.byref(written), None)
            if not ok_w:
                return ""
            buf = ctypes.create_string_buffer(2048)
            read_n = wintypes.DWORD(0)
            ok_r = kernel32.ReadFile(handle, buf, 2048, ctypes.byref(read_n), None)
            if not ok_r or read_n.value <= 0:
                return ""
            return buf.raw[: read_n.value].decode("utf-8", errors="ignore")

        raw = _tx_rx(b"AT+DEVCONINFO\r\n")
        parsed = parse_samsung_at_response(raw)
        if not parsed.get("model_code"):
            raw2 = _tx_rx(b"AT+CGMM\r\n")
            parsed = parse_samsung_at_response(raw + "\n" + raw2)
        return parsed
    except Exception:
        return {}
    finally:
        if handle is not None:
            try:
                ctypes.windll.kernel32.CloseHandle(handle)  # type: ignore[attr-defined]
            except Exception:
                pass
        lock.release()


# ─── Fastboot Optional Probe (Zero USB Debugging, Physical Buttons Only) ──────

_FASTBOOT_PIDS = {"D00D", "4EE0", "0C01", "D001"}
_FASTBOOT_PROD_RE = re.compile(r"product\s*:\s*([a-z0-9_-]{2,24})", re.IGNORECASE)


def probe_fastboot_product(timeout_sec: float = 0.45) -> str:
    """Query `fastboot getvar product` if fastboot is installed on PATH (never ships unsigned .exe)."""
    fb_bin = shutil.which("fastboot")
    if not fb_bin:
        return ""
    try:
        kwargs: dict[str, Any] = {
            "capture_output": True,
            "text": True,
            "timeout": timeout_sec,
        }
        if sys.platform == "win32":
            kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
        proc = subprocess.run([fb_bin, "getvar", "product"], **kwargs)
        combined = f"{proc.stdout}\n{proc.stderr}"
        m = _FASTBOOT_PROD_RE.search(combined)
        return m.group(1).strip().lower() if m else ""
    except Exception:
        return ""


# ─── Windows Native SetupAPI Scanner (< 15 ms, In-Process ctypes) ─────────────

_VID_PID_RE = re.compile(r"VID_([0-9A-F]{4})&PID_([0-9A-F]{4})", re.IGNORECASE)
_INSTANCE_SERIAL_RE = re.compile(
    r"VID_[0-9A-F]{4}&PID_[0-9A-F]{4}(?:&MI_[0-9A-F]{2})?[\\#]([^\\#]+)",
    re.IGNORECASE,
)


def _extract_vid_pid_serial(instance_id: str) -> tuple[str, str, str]:
    m = _VID_PID_RE.search(instance_id or "")
    if not m:
        return "", "", ""
    vid = m.group(1).upper()
    pid = m.group(2).upper()
    serial = ""
    ms = _INSTANCE_SERIAL_RE.search(instance_id or "")
    if ms:
        cand = ms.group(1).strip()
        # Composite Windows sub-interfaces sometimes have auto-generated "6&1a2b3c&0&0001"
        if "&" not in cand or "CPID:" in cand.upper():
            serial = cand
    return vid, pid, serial


def scan_windows_setupapi() -> list[RawUsbNode]:
    """Enumerate all connected smartphone USB/WPD/Modem nodes in <15ms via Windows SetupAPI."""
    if sys.platform != "win32":
        return []

    try:
        from ctypes import wintypes

        setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

        class GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", wintypes.DWORD),
                ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        class SP_DEVINFO_DATA(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("ClassGuid", GUID),
                ("DevInst", wintypes.DWORD),
                ("Reserved", ctypes.c_void_p),
            ]

        class DEVPROPKEY(ctypes.Structure):
            _fields_ = [
                ("fmtid", GUID),
                ("pid", wintypes.ULONG),
            ]

        # DEVPKEY_Device_BusReportedDeviceDesc = {540b947e-8b40-45bc-a8a2-6a0b894cbda2}, 4
        DEVPKEY_BUS_REPORTED_DESC = DEVPROPKEY(
            GUID(
                0x540B947E,
                0x8B40,
                0x45BC,
                (ctypes.c_ubyte * 8)(0xA8, 0xA2, 0x6A, 0x0B, 0x89, 0x4C, 0xBD, 0xA2),
            ),
            4,
        )

        DIGCF_PRESENT = 0x00000002
        DIGCF_ALLCLASSES = 0x00000004
        SPDRP_DEVICEDESC = 0x00000000
        SPDRP_CLASS = 0x00000007
        SPDRP_FRIENDLYNAME = 0x0000000C
        DICS_FLAG_GLOBAL = 0x00000001
        DIREG_DEV = 0x00000001
        KEY_READ = 0x20019
        INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

        setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, wintypes.HWND, wintypes.DWORD]
        setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p
        setupapi.SetupDiEnumDeviceInfo.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(SP_DEVINFO_DATA)]
        setupapi.SetupDiEnumDeviceInfo.restype = wintypes.BOOL
        setupapi.SetupDiGetDeviceInstanceIdW.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(SP_DEVINFO_DATA),
            wintypes.LPWSTR,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        setupapi.SetupDiGetDeviceInstanceIdW.restype = wintypes.BOOL
        setupapi.SetupDiGetDeviceRegistryPropertyW.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(SP_DEVINFO_DATA),
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        setupapi.SetupDiGetDeviceRegistryPropertyW.restype = wintypes.BOOL
        setupapi.SetupDiGetDevicePropertyW.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(SP_DEVINFO_DATA),
            ctypes.POINTER(DEVPROPKEY),
            ctypes.POINTER(wintypes.ULONG),
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            wintypes.DWORD,
        ]
        setupapi.SetupDiGetDevicePropertyW.restype = wintypes.BOOL
        setupapi.SetupDiOpenDevRegKey.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(SP_DEVINFO_DATA),
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
        ]
        setupapi.SetupDiOpenDevRegKey.restype = wintypes.HKEY
        setupapi.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]
        setupapi.SetupDiDestroyDeviceInfoList.restype = wintypes.BOOL

        advapi32.RegQueryValueExW.argtypes = [
            wintypes.HKEY,
            wintypes.LPCWSTR,
            ctypes.c_void_p,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.c_void_p,
            ctypes.POINTER(wintypes.DWORD),
        ]
        advapi32.RegQueryValueExW.restype = wintypes.LONG
        advapi32.RegCloseKey.argtypes = [wintypes.HKEY]
        advapi32.RegCloseKey.restype = wintypes.LONG

        hdev = setupapi.SetupDiGetClassDevsW(None, None, None, DIGCF_PRESENT | DIGCF_ALLCLASSES)
        if not hdev or hdev == INVALID_HANDLE_VALUE:
            return []

        nodes: list[RawUsbNode] = []
        id_buf = ctypes.create_unicode_buffer(512)
        str_buf = ctypes.create_unicode_buffer(512)
        req = wintypes.DWORD(0)
        reg_type = wintypes.DWORD(0)
        prop_type = wintypes.ULONG(0)

        def _get_reg_str(dev_data: SP_DEVINFO_DATA, prop: int) -> str:
            if setupapi.SetupDiGetDeviceRegistryPropertyW(
                hdev,
                ctypes.byref(dev_data),
                prop,
                ctypes.byref(reg_type),
                str_buf,
                ctypes.sizeof(str_buf),
                ctypes.byref(req),
            ):
                return str_buf.value.strip()
            return ""

        def _get_bus_desc(dev_data: SP_DEVINFO_DATA) -> str:
            if setupapi.SetupDiGetDevicePropertyW(
                hdev,
                ctypes.byref(dev_data),
                ctypes.byref(DEVPKEY_BUS_REPORTED_DESC),
                ctypes.byref(prop_type),
                str_buf,
                ctypes.sizeof(str_buf),
                ctypes.byref(req),
                0,
            ):
                return str_buf.value.strip()
            return ""

        def _get_port_name(dev_data: SP_DEVINFO_DATA) -> str:
            hkey = setupapi.SetupDiOpenDevRegKey(
                hdev, ctypes.byref(dev_data), DICS_FLAG_GLOBAL, 0, DIREG_DEV, KEY_READ
            )
            if not hkey or hkey == INVALID_HANDLE_VALUE:
                return ""
            try:
                cb = wintypes.DWORD(ctypes.sizeof(str_buf))
                rc = advapi32.RegQueryValueExW(
                    hkey, "PortName", None, ctypes.byref(reg_type), str_buf, ctypes.byref(cb)
                )
                if rc == 0:
                    val = str_buf.value.strip().upper()
                    if re.match(r"^COM\d{1,3}$", val):
                        return val
            finally:
                advapi32.RegCloseKey(hkey)
            return ""

        try:
            idx = 0
            while True:
                dev_data = SP_DEVINFO_DATA()
                dev_data.cbSize = ctypes.sizeof(SP_DEVINFO_DATA)
                if not setupapi.SetupDiEnumDeviceInfo(hdev, idx, ctypes.byref(dev_data)):
                    break
                idx += 1

                if not setupapi.SetupDiGetDeviceInstanceIdW(
                    hdev, ctypes.byref(dev_data), id_buf, 512, ctypes.byref(req)
                ):
                    continue
                inst = id_buf.value
                vid, pid, serial = _extract_vid_pid_serial(inst)
                if not vid or vid not in USB_VENDOR_IDS:
                    continue

                friendly = _get_reg_str(dev_data, SPDRP_FRIENDLYNAME)
                desc = _get_reg_str(dev_data, SPDRP_DEVICEDESC)
                cls = _get_reg_str(dev_data, SPDRP_CLASS)
                bus_desc = _get_bus_desc(dev_data)

                com_port = ""
                if cls.lower() in ("modem", "ports") or "modem" in desc.lower() or "modem" in friendly.lower():
                    m_com = _COM_PORT_RE.search(friendly)
                    com_port = m_com.group(1).upper() if m_com else _get_port_name(dev_data)

                nodes.append(
                    RawUsbNode(
                        instance_id=inst,
                        vid=vid,
                        pid=pid,
                        serial=serial,
                        friendly_name=friendly,
                        device_desc=desc,
                        bus_reported_desc=bus_desc,
                        com_port=com_port,
                        device_class=cls,
                    )
                )
        finally:
            setupapi.SetupDiDestroyDeviceInfoList(hdev)

        return nodes
    except Exception:
        return []


# ─── Smart Physical-Device Grouping & Resolution Pipeline ─────────────────────

def _group_nodes_by_phone(nodes: list[RawUsbNode]) -> dict[str, list[RawUsbNode]]:
    """Collapse multiple USB/WPD/Modem interfaces of the same physical phone into one group."""
    groups: dict[str, list[RawUsbNode]] = {}
    # Prefer grouping by (vid, serial) when serial is known; attach serial-less sibling interfaces of same VID
    vid_serial_keys: dict[str, list[str]] = {}
    serial_nodes: list[RawUsbNode] = []
    other_nodes: list[RawUsbNode] = []
    for n in nodes:
        if n.serial:
            serial_nodes.append(n)
        else:
            other_nodes.append(n)

    for n in serial_nodes:
        key = f"usb:{n.vid}:{n.serial}"
        groups.setdefault(key, []).append(n)
        vid_serial_keys.setdefault(n.vid, [])
        if key not in vid_serial_keys[n.vid]:
            vid_serial_keys[n.vid].append(key)

    for n in other_nodes:
        existing_for_vid = vid_serial_keys.get(n.vid) or []
        if len(existing_for_vid) == 1:
            groups[existing_for_vid[0]].append(n)
        else:
            key = f"usb:{n.vid}:{n.pid or 'generic'}"
            groups.setdefault(key, []).append(n)

    return groups


def _group_signature(nodes: list[RawUsbNode]) -> tuple[tuple[str, ...], ...]:
    """Stable signature of a phone's active interfaces (changes when unlocked -> MTP or Modem mounts)."""
    return tuple(
        sorted(
            (
                n.vid,
                n.pid,
                n.serial,
                n.com_port,
                n.bus_reported_desc,
                n.friendly_name,
                n.device_class,
            )
            for n in nodes
        )
    )


def _locked_hint_for_brand(brand: str, is_apple_no_usbmux: bool = False) -> str:
    b_low = (brand or "").lower()
    if "apple" in b_low:
        if is_apple_no_usbmux:
            return (
                "iPhone détecté mais Apple Mobile Device Service (iTunes bureau) est absent — "
                "installez iTunes depuis apple.com, ou passez en mode Récupération (Vol+, Vol−, maintenir Power)."
            )
        return (
            "iPhone verrouillé depuis > 1 h (mode Restriction USB) — déverrouillez l'écran "
            "ou passez en mode Récupération (Vol+, Vol−, maintenir Power) pour lecture CPID."
        )
    if "samsung" in b_low:
        return (
            "Samsung détecté (verrouillé / Bloqueur auto actif) — installez le pilote USB Samsung "
            "ou déverrouillez et autorisez le transfert de fichiers (MTP)."
        )
    return (
        f"{brand} détecté en mode Charge seule — déverrouillez et touchez « Transfert de fichiers », "
        "ou démarrez en Fastboot (Vol− + Power) pour identification sans écran."
    )


# ─── Asynchronous USB Connection Manager (Debounce + Cache + Escalation + SSE)

class UsbDeviceManager:
    """Manages USB lifecycle, debounced targeted probing, caching, escalation retries, and SSE fanout."""

    def __init__(
        self,
        *,
        scanner_fn: Callable[[], list[RawUsbNode]] | None = None,
        apple_probe_fn: Callable[[], tuple[list[dict[str, Any]], bool]] | None = None,
        samsung_at_fn: Callable[[str], dict[str, str]] | None = None,
        fastboot_fn: Callable[[], str] | None = None,
        poll_interval_sec: float = 0.8,
        debounce_sec: float = 0.30,
        escalation_delays: tuple[float, ...] = (1.2, 2.5, 4.0),
    ) -> None:
        self._scanner_fn = scanner_fn or scan_windows_setupapi
        self._apple_probe_fn = apple_probe_fn or probe_apple_usbmuxd
        self._samsung_at_fn = samsung_at_fn or probe_samsung_com_port
        self._fastboot_fn = fastboot_fn or probe_fastboot_product
        self._poll_interval = poll_interval_sec
        self._debounce_sec = debounce_sec
        self._escalation_delays = escalation_delays

        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._scan_lock = asyncio.Lock()

        # Cache keyed by physical device_key: (topology_signature, DetectedUsbDevice)
        self._cache: dict[str, tuple[Any, DetectedUsbDevice]] = {}
        # Retry counters for brand_only devices: device_key -> (attempt_count, next_retry_ts)
        self._retries: dict[str, tuple[int, float]] = {}
        self._last_topology: Any = None
        self._diagnostics: dict[str, Any] = {
            "platform": sys.platform,
            "usb_scanner_ready": sys.platform == "win32" or scanner_fn is not None,
            "apple_usbmuxd": "unknown",
            "fastboot_cli": bool(shutil.which("fastboot")),
            "last_scan_ms": 0,
        }
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()

    def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._watch_loop(), name="station-m-usb-watcher")

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=32)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(q)

    def _broadcast(self, change: str) -> None:
        payload = self.get_snapshot(change=change)
        dead: list[asyncio.Queue[dict[str, Any]]] = []
        for q in self._subscribers:
            try:
                if q.full():
                    q.get_nowait()
                q.put_nowait(payload)
            except Exception:
                dead.append(q)
        for q in dead:
            self._subscribers.discard(q)

    def get_snapshot(self, change: str = "snapshot") -> dict[str, Any]:
        devices = sorted(
            (entry[1].to_dict() for entry in self._cache.values()),
            key=lambda d: (d["confidence"] != "exact", d["detected_at"]),
        )
        return {
            "change": change,
            "devices": devices,
            "diagnostics": dict(self._diagnostics),
            "ts": round(time.time(), 3),
        }

    async def _watch_loop(self) -> None:
        # Initial silent probe (also populates diagnostics)
        try:
            await self.scan_once(force=False, allow_debounce=False)
        except Exception:
            pass

        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self._poll_interval)
                break
            except asyncio.TimeoutError:
                pass
            try:
                await self.scan_once(force=False, allow_debounce=True)
            except asyncio.CancelledError:
                break
            except Exception:
                pass

    async def scan_once(self, *, force: bool = False, allow_debounce: bool = True) -> dict[str, Any]:
        """Run one topology check; only probe newly attached, changed, or force-refreshed devices."""
        async with self._scan_lock:
            t0 = time.perf_counter()
            raw_nodes = await asyncio.to_thread(self._scanner_fn)
            grouped = _group_nodes_by_phone(raw_nodes)

            # On macOS/Linux (using default no-op Windows scanner), still allow direct usbmuxd check
            using_default_scanner = self._scanner_fn is scan_windows_setupapi
            has_apple_node = any(n.vid == "05AC" for n in raw_nodes)
            need_direct_apple = has_apple_node or force or (sys.platform != "win32" and using_default_scanner)

            # Fast path: if not forced, no topology change, and no pending escalation retry -> 0 ms work!
            now = time.time()
            current_topology = tuple(sorted((k, _group_signature(v)) for k, v in grouped.items()))
            due_retries = [
                k for k, (_cnt, next_ts) in self._retries.items()
                if k in grouped and now >= next_ts
            ]
            if (
                not force
                and self._last_topology is not None
                and current_topology == self._last_topology
                and not due_retries
                and (not need_direct_apple or not using_default_scanner)
            ):
                self._diagnostics["last_scan_ms"] = int((time.perf_counter() - t0) * 1000)
                return self.get_snapshot(change="unchanged")

            # Debounce brand-new arrivals briefly so Windows finishes mounting composite MTP/Modem/Apple interfaces
            new_keys = set(grouped.keys()) - set(self._cache.keys())
            if allow_debounce and new_keys and self._debounce_sec > 0:
                await asyncio.sleep(self._debounce_sec)
                raw_nodes = await asyncio.to_thread(self._scanner_fn)
                grouped = _group_nodes_by_phone(raw_nodes)
                has_apple_node = any(n.vid == "05AC" for n in raw_nodes)
                need_direct_apple = has_apple_node or force or sys.platform != "win32"
                current_topology = tuple(sorted((k, _group_signature(v)) for k, v in grouped.items()))

            # Query Apple usbmuxd once per scan cycle if an Apple device is present (or on forced scan / non-Windows)
            apple_devices: list[dict[str, Any]] = []
            if need_direct_apple:
                apple_devices, mux_ok = await asyncio.to_thread(self._apple_probe_fn)
                self._diagnostics["apple_usbmuxd"] = "ok" if mux_ok else "unavailable"
            else:
                mux_ok = self._diagnostics.get("apple_usbmuxd") == "ok"

            # Build synthetic groups for Apple devices discovered directly via usbmuxd when not in SetupAPI
            for adev in apple_devices:
                udid = adev.get("udid") or ""
                if not any(n.vid == "05AC" and (not udid or n.serial.lower() == udid.lower()) for n in raw_nodes):
                    key = f"usb:05AC:{udid or 'apple'}"
                    grouped.setdefault(
                        key,
                        [
                            RawUsbNode(
                                instance_id=f"USBMUX\\VID_05AC&PID_{adev.get('product_id') or '12A8'}\\{udid}",
                                vid="05AC",
                                pid=adev.get("product_id") or "12A8",
                                serial=udid,
                                friendly_name="Apple iPhone",
                                device_desc="Apple Mobile Device USB Driver",
                            )
                        ],
                    )

            changed = False
            change_type = "unchanged"

            # 1. Remove detached devices immediately
            detached_keys = [k for k in list(self._cache.keys()) if k not in grouped]
            for dk in detached_keys:
                self._cache.pop(dk, None)
                self._retries.pop(dk, None)
                changed = True
                change_type = "detached"

            # 2. Probe new, changed, forced, or retry-due devices
            for dev_key, dev_nodes in grouped.items():
                sig = _group_signature(dev_nodes)
                cached = self._cache.get(dev_key)
                should_probe = (
                    force
                    or cached is None
                    or cached[0] != sig
                    or dev_key in due_retries
                    or (
                        dev_nodes[0].vid == "05AC"
                        and cached is not None
                        and cached[1].confidence != "exact"
                        and bool(apple_devices)
                    )
                )
                if not should_probe:
                    continue

                detected = await self._probe_phone_group(
                    dev_key,
                    dev_nodes,
                    apple_devices=apple_devices,
                    usbmuxd_ok=mux_ok,
                )
                prev_dev = cached[1] if cached else None
                self._cache[dev_key] = (sig, detected)

                # Manage smart escalation retry for locked / brand_only phones
                if detected.confidence == "exact":
                    self._retries.pop(dev_key, None)
                else:
                    prev_attempts = self._retries.get(dev_key, (0, 0.0))[0]
                    if prev_attempts < len(self._escalation_delays):
                        delay = self._escalation_delays[prev_attempts]
                        self._retries[dev_key] = (prev_attempts + 1, time.time() + delay)
                    else:
                        self._retries.pop(dev_key, None)

                if prev_dev is None:
                    changed = True
                    change_type = "attached"
                elif (
                    prev_dev.model != detected.model
                    or prev_dev.status != detected.status
                    or prev_dev.confidence != detected.confidence
                    or prev_dev.raw_code != detected.raw_code
                ):
                    changed = True
                    change_type = "updated"

            self._last_topology = current_topology
            self._diagnostics["last_scan_ms"] = int((time.perf_counter() - t0) * 1000)

            if changed:
                self._broadcast(change_type)
            return self.get_snapshot(change=change_type if changed else "snapshot")

    async def _probe_phone_group(
        self,
        dev_key: str,
        nodes: list[RawUsbNode],
        *,
        apple_devices: list[dict[str, Any]],
        usbmuxd_ok: bool,
    ) -> DetectedUsbDevice:
        t0 = time.perf_counter()
        vid = nodes[0].vid.upper()
        pid = nodes[0].pid.upper()
        brand = resolve_usb_vendor(vid) or "Smartphone"

        # ── Route 1: Apple (VID 05AC) ────────────────────────────────────────
        if vid == "05AC":
            # 1a. Recovery / DFU Mode (PID 1281 / 1227) — works even after >1h USB Restricted Mode!
            for n in nodes:
                if n.pid.upper() in ("1281", "1227") or "CPID:" in n.instance_id.upper():
                    rec = resolve_apple_recovery(n.instance_id)
                    if rec:
                        return DetectedUsbDevice(
                            device_key=dev_key,
                            status="recovery",
                            brand="Apple",
                            model=rec.full_name,
                            raw_code=rec.matched_code,
                            connection_method="apple_recovery",
                            confidence="exact",
                            probe_ms=int((time.perf_counter() - t0) * 1000),
                            vid=vid,
                            pid=n.pid,
                        )

            # 1b. Normal mode via usbmuxd + unauthenticated lockdownd (zero Trust needed)
            matched_apple: dict[str, Any] | None = None
            serials = {n.serial.lower() for n in nodes if n.serial}
            for adev in apple_devices:
                if serials and adev.get("udid", "").lower() in serials:
                    matched_apple = adev
                    break
            if matched_apple is None and len(apple_devices) == 1:
                matched_apple = apple_devices[0]

            if matched_apple:
                pt = matched_apple.get("product_type") or ""
                hw = matched_apple.get("hardware_model") or ""
                ios_ver = matched_apple.get("product_version") or ""
                res = resolve_model_code(pt, allow_fastboot_codename=False) or resolve_model_code(
                    hw, allow_fastboot_codename=False
                )
                if res:
                    return DetectedUsbDevice(
                        device_key=dev_key,
                        status="resolved",
                        brand="Apple",
                        model=res.full_name,
                        raw_code=pt or hw,
                        os_version=f"iOS {ios_ver}" if ios_ver else "",
                        connection_method="apple_usbmuxd",
                        confidence="exact",
                        probe_ms=int((time.perf_counter() - t0) * 1000),
                        vid=vid,
                        pid=pid,
                    )

            return DetectedUsbDevice(
                device_key=dev_key,
                status="brand_only",
                brand="Apple",
                model="Apple iPhone / iPad",
                connection_method="usb_vid_only",
                confidence="brand_only",
                hint_fr=_locked_hint_for_brand("Apple", is_apple_no_usbmux=not usbmuxd_ok),
                probe_ms=int((time.perf_counter() - t0) * 1000),
                vid=vid,
                pid=pid,
            )

        # ── Route 2: Instant SetupAPI BusReportedDeviceDesc / WPD FriendlyName (all Androids, <1ms)
        descriptor_match = self._resolve_from_nodes(nodes)
        if descriptor_match:
            return DetectedUsbDevice(
                device_key=dev_key,
                status="resolved",
                brand=descriptor_match.brand,
                model=descriptor_match.full_name,
                raw_code=descriptor_match.matched_code,
                connection_method="windows_wpd_mtp",
                confidence="exact",
                probe_ms=int((time.perf_counter() - t0) * 1000),
                vid=vid,
                pid=pid,
            )

        # ── Route 3: Samsung USB Modem AT+DEVCONINFO (VID 04E8 only, works even locked!) ──
        if vid == "04E8":
            com_ports = sorted({n.com_port for n in nodes if n.com_port})
            for port in com_ports:
                try:
                    at_info = await asyncio.wait_for(
                        asyncio.to_thread(self._samsung_at_fn, port),
                        timeout=0.55,
                    )
                except Exception:
                    at_info = {}
                code = at_info.get("model_code") or ""
                if code:
                    res = resolve_model_code(code, allow_fastboot_codename=False)
                    model_name = res.full_name if res else f"Samsung {code}"
                    return DetectedUsbDevice(
                        device_key=dev_key,
                        status="resolved",
                        brand="Samsung",
                        model=model_name,
                        raw_code=code,
                        connection_method="samsung_at_modem",
                        confidence="exact",
                        probe_ms=int((time.perf_counter() - t0) * 1000),
                        vid=vid,
                        pid=pid,
                    )

        # ── Route 4: Fastboot Mode (physical buttons Vol− + Power, zero USB Debugging) ──
        is_fastboot = any(
            n.pid.upper() in _FASTBOOT_PIDS
            or "fastboot" in n.device_desc.lower()
            or "bootloader" in n.device_desc.lower()
            or "fastboot" in n.friendly_name.lower()
            for n in nodes
        )
        if is_fastboot:
            try:
                codename = await asyncio.wait_for(
                    asyncio.to_thread(self._fastboot_fn),
                    timeout=0.55,
                )
            except Exception:
                codename = ""
            if codename:
                res = resolve_model_code(codename, allow_fastboot_codename=True)
                if res:
                    return DetectedUsbDevice(
                        device_key=dev_key,
                        status="fastboot",
                        brand=res.brand,
                        model=res.full_name,
                        raw_code=codename,
                        connection_method="android_fastboot",
                        confidence="exact",
                        probe_ms=int((time.perf_counter() - t0) * 1000),
                        vid=vid,
                        pid=pid,
                    )

        # ── Fallback: Brand detected by USB VID, waiting for unlock/MTP or button mode ──
        return DetectedUsbDevice(
            device_key=dev_key,
            status="brand_only",
            brand=brand,
            model=brand,
            connection_method="usb_vid_only",
            confidence="brand_only",
            hint_fr=_locked_hint_for_brand(brand),
            probe_ms=int((time.perf_counter() - t0) * 1000),
            vid=vid,
            pid=pid,
        )

    @staticmethod
    def _resolve_from_nodes(nodes: list[RawUsbNode]) -> ResolvedModel | None:
        # Prioritize BusReportedDeviceDesc (raw USB iProduct) and WPD FriendlyName over generic INF descriptions
        candidates: list[str] = []
        for n in nodes:
            if n.bus_reported_desc:
                candidates.append(n.bus_reported_desc)
            if n.friendly_name:
                candidates.append(n.friendly_name)
            if n.device_desc:
                candidates.append(n.device_desc)
        for text in candidates:
            res = resolve_model_code(text, allow_fastboot_codename=False)
            if res:
                return res
        return None


# Singleton instance managed by FastAPI lifespan
usb_manager = UsbDeviceManager()
