"""User preferences and Windows user-bound storage for the share token."""
from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import parse_qs, urlsplit

APP_DIR = Path(os.environ["LOCALAPPDATA"]) / "PolarisDesk"
SETTINGS = APP_DIR / "settings.json"


class Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]


def _dpapi(data: bytes, protect: bool) -> bytes:
    source = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    incoming, outgoing = Blob(len(data), source), Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    name = "CryptProtectData" if protect else "CryptUnprotectData"
    fn = getattr(crypt, name)
    fn.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                   ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    fn.restype = wintypes.BOOL
    if not fn(ctypes.byref(incoming), None, None, None, None, 1, ctypes.byref(outgoing)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(outgoing.data, outgoing.size)
    finally:
        free = ctypes.WinDLL("kernel32", use_last_error=True).LocalFree
        free.argtypes = [ctypes.c_void_p]
        free.restype = ctypes.c_void_p
        free(outgoing.data)


def parse_share(value: str) -> tuple[str, int, bytes]:
    value = value.strip().replace(r"\:", ":").replace(r"\.", ".")
    url = urlsplit(value)
    path = url.path.strip("/").split("/")
    if url.scheme == "polaris" and url.netloc == "device-share":
        path.insert(0, "device-share")
    elif url.scheme != "https" or url.hostname != "l.polaris-iot.com":
        raise ValueError("Вставь ссылку «Поделиться устройством» из IQ Home.")
    if len(path) != 4 or path[:2] != ["device-share", "polaris"] or not re.fullmatch(r"[1-9][0-9]{0,4}", path[2]):
        raise ValueError("Ожидается ссылка устройства Polaris IQ Home.")
    mac, token = path[3].lower(), parse_qs(url.query).get("token", [""])[0]
    if not re.fullmatch(r"[a-f0-9]{12}", mac) or not re.fullmatch(r"[a-fA-F0-9]{32}", token):
        raise ValueError("Ссылка неполная или токен повреждён.")
    return mac, int(path[2]), bytes.fromhex(token)


def load() -> dict:
    try:
        data = json.loads(SETTINGS.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {}
        if "devices" not in data:
            active = data.pop("mac", "")
            device = {key: data.pop(key) for key in ("protected_token", "target", "schedules", "last_runs")
                      if key in data}
            data["devices"] = {active: device} if active else {}
            data["active"] = active
        return data
    except (OSError, ValueError):
        return {}


def save(values: dict):
    APP_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=APP_DIR,
                                     suffix=".tmp", delete=False) as handle:
        temp = Path(handle.name)
        try:
            json.dump(values, handle, ensure_ascii=False, indent=2)
        except BaseException:
            handle.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, SETTINGS)
    finally:
        temp.unlink(missing_ok=True)


def get_token(values: dict) -> bytes:
    try:
        token = _dpapi(base64.b64decode(values.get("protected_token", ""), validate=True), False)
        return token if len(token) == 16 else b""
    except (OSError, ValueError, TypeError):
        return b""


def set_share(values: dict, share: str):
    mac, device_type, token = parse_share(share)
    protected = base64.b64encode(_dpapi(token, True)).decode("ascii")
    devices = values.get("devices", {})
    device = devices.get(mac, {})
    if device.get("type") not in (None, device_type):
        raise ValueError("Этот идентификатор уже сохранён с другим типом устройства.")
    updated = {**values, "active": mac, "devices": {
        **devices, mac: {**device, "type": device_type, "protected_token": protected}
    }}
    save(updated)
    values.update(updated)
