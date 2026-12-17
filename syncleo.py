"""Local Syncleo discovery, authentication and command transport."""
from __future__ import annotations

import hashlib
import ipaddress
import re
import socket
import struct
import threading
import time
from dataclasses import dataclass
from queue import Empty, Queue
from typing import NamedTuple

from cryptography.hazmat.primitives import padding, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from zeroconf import IPVersion, Zeroconf

from profiles import Profile, lookup

SERVICE = "_syncleo._udp.local."
HANDSHAKE, MODE, TARGET, ERROR, SOUND, TEMPERATURE = 0, 1, 2, 7, 9, 0x14
BACKLIGHT, CHILD_LOCK, NIGHT, PROGRAM, HARDWARE, PING = 0x1C, 0x1E, 0x32, 0x42, 0x8F, 0xFF
ACK, CMD = 0, 1
MODES = {0: "Ожидание", 1: "Кипячение", 2: "Кипячение с удержанием",
         3: "Нагрев", 4: "Нагрев с удержанием", 5: "IQ-кипячение"}
START_MODES = (1, 2, 3, 4, 5)
SWITCHES = {SOUND: "sound", BACKLIGHT: "backlight", CHILD_LOCK: "child_lock", NIGHT: "night"}
PRESETS = {"Чёрный чай": 100, "Детская смесь": 40, "Растворимый кофе": 95,
           "Зелёный чай": 80, "Цветочный чай": 80, "Чай в пакетиках": 100,
           "Красный чай": 90, "Пуэр": 95, "Улун": 90, "Белый чай": 65, "Травяной чай": 90}


class DeviceError(Exception):
    pass


class Endpoint(NamedTuple):
    ip: str
    port: int
    public: bytes
    firmware: str
    device_type: int


def endpoint_settings(endpoint: Endpoint) -> dict:
    return {"ip": endpoint.ip, "port": endpoint.port, "public": endpoint.public.hex(),
            "firmware": endpoint.firmware, "device_type": endpoint.device_type}


def cached_endpoint(values: dict | None) -> Endpoint | None:
    if not isinstance(values, dict):
        return None
    try:
        address = ipaddress.IPv4Address(values["ip"])
        port = values["port"]
        public = bytes.fromhex(values["public"])
        firmware = values["firmware"]
        device_type = values["device_type"]
        if (not address.is_private or address.is_loopback or address.is_unspecified
                or type(port) is not int or not 1 <= port <= 65535
                or len(public) != 32 or not isinstance(firmware, str)
                or type(device_type) is not int or not 1 <= device_type <= 99999):
            return None
        return Endpoint(str(address), port, public, firmware, device_type)
    except (ValueError, KeyError, TypeError):
        return None


@dataclass(frozen=True)
class Request:
    label: str
    commands: tuple[tuple[int, bytes], ...]
    schedule_id: str | None = None


def heat_commands(profile: Profile, mode: int, temperature: int) -> tuple[tuple[int, bytes], ...]:
    limits = profile.modes.get(mode)
    if limits is None:
        raise ValueError("Режим недоступен для этой модели")
    low, high, step = limits
    if low == high:
        return ((MODE, bytes([mode])),)
    if not low <= temperature <= high or (temperature - low) % step:
        raise ValueError(f"Допустимая температура: {low}–{high} °C, шаг {step} °C")
    return ((TARGET, struct.pack("<H", temperature)), (MODE, bytes([mode])))


def validate_request(profile: Profile, request: Request):
    commands = request.commands
    feature_codes = {SOUND: "volume", BACKLIGHT: "backlight", CHILD_LOCK: "child_lock", NIGHT: "night"}
    for index, (code, data) in enumerate(commands):
        if code == MODE and len(data) == 1:
            if data == b"\x00" and profile.modes and len(commands) == 1:
                return
            temperature = 100
            if index == 1 and commands[0][0] == TARGET and len(commands[0][1]) == 2:
                temperature = int.from_bytes(commands[0][1], "little")
            if commands == heat_commands(profile, data[0], temperature):
                return
        elif code == TARGET and len(data) == 2:
            value = int.from_bytes(data, "little")
            if len(commands) == 1 and any(
                low < high and low <= value <= high and (value - low) % step == 0
                for low, high, step in profile.modes.values()
            ):
                return
            if len(commands) == 2 and index == 0 and commands[1][0] == MODE:
                continue
        elif code in feature_codes and feature_codes[code] in profile.features and data in (b"\x00", b"\x01"):
            continue
        elif code == PROGRAM and "rgb" in profile.features and len(data) == 4 and data[0] == 0:
            continue
        raise ValueError("Команда недоступна для этой модели")


def frame(seq: int, kind: int, payload: bytes) -> bytes:
    return struct.pack("<BBH", seq, kind, len(payload)) + payload


def read_frame(packet: bytes) -> tuple[int, int, bytes]:
    if len(packet) < 4:
        raise ValueError("Short Syncleo frame")
    seq, kind, size = struct.unpack_from("<BBH", packet)
    if size != len(packet) - 4:
        raise ValueError("Invalid Syncleo frame length")
    return seq, kind, packet[4:]


def rotate(data: bytes, n: int) -> bytes:
    return data[n:] + data[:n]


def encrypt(key: bytes, iv: bytes, data: bytes, pad: bool) -> bytes:
    if pad:
        padder = padding.PKCS7(128).padder()
        data = padder.update(data) + padder.finalize()
    ctx = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    return ctx.update(data) + ctx.finalize()


class CryptoSession:
    def __init__(self, public: bytes):
        private = X25519PrivateKey.generate()
        self.public = private.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        )[::-1]
        shared = private.exchange(X25519PublicKey.from_public_bytes(public[::-1]))
        key = hashlib.sha256(shared[::-1]).digest()
        self.iv, self.key = key[:16], key[16:]

    def hello(self, token: bytes) -> bytes:
        secret = encrypt(self.key, self.iv, token, pad=False)
        return frame(0, CMD, bytes([HANDSHAKE]) + self.public + secret)

    def send(self, seq: int, kind: int, payload: bytes) -> bytes:
        key, iv = rotate(self.key, seq & 15), rotate(self.iv, seq >> 4)
        return frame(seq, kind, encrypt(key, iv, bytes([seq]) + payload, pad=True))

    def receive(self, packet: bytes) -> tuple[int, int, bytes]:
        seq, kind, ciphertext = read_frame(packet)
        key, iv = rotate(self.iv, seq & 15), rotate(self.key, seq >> 4)
        ctx = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
        data = ctx.update(ciphertext) + ctx.finalize()
        unpadder = padding.PKCS7(128).unpadder()
        data = unpadder.update(data) + unpadder.finalize()
        if not data or data[0] != seq:
            raise ValueError("Invalid Syncleo sequence")
        return seq, kind, data[1:]


def find_device(mac: str, discovery: Zeroconf) -> Endpoint:
    if not re.fullmatch(r"[a-f0-9]{12}", mac):
        raise DeviceError("Проверь идентификатор чайника")
    name = f"{mac}.{SERVICE}"
    info = discovery.get_service_info(SERVICE, name, timeout=2200)
    if not info or not info.port:
        raise DeviceError("Чайник пока не найден в локальной сети")
    addresses = info.parsed_addresses(IPVersion.V4Only)
    addresses = [ip for ip in addresses if ipaddress.ip_address(ip).is_private]
    if not addresses:
        raise DeviceError("Нет локального IPv4-адреса чайника")
    try:
        public = bytes.fromhex(info.properties[b"public"].decode("ascii"))
        if len(public) != 32:
            raise ValueError("Invalid X25519 key")
        firmware = info.properties.get(b"firmware", b"").decode("ascii")
        device_type = int(info.properties[b"devtype"])
        if not 1 <= device_type <= 99999:
            raise ValueError("Invalid device type")
    except (KeyError, ValueError):
        raise DeviceError("Некорректный ответ mDNS от чайника") from None
    return Endpoint(addresses[0], info.port, public, firmware, device_type)


def read_state(payload: bytes) -> dict:
    if len(payload) < 2:
        return {}
    code, data = payload[0], payload[1:]
    if code in SWITCHES:
        return {SWITCHES[code]: bool(data[0])}
    if code in (TEMPERATURE, TARGET) and len(data) >= 2:
        key = "temperature" if code == TEMPERATURE else "target"
        return {key: data[0] + (data[1] / 100 if code == TEMPERATURE and data[1] <= 99 else 0)}
    if code in (MODE, ERROR):
        return {"mode" if code == MODE else "error": data[0]}
    if code == PROGRAM and len(data) == 4 and data[0] == 0:
        return {"color": tuple(data[1:])}
    if code == HARDWARE and len(data) == 3:
        return {"hardware": ".".join(map(str, data))}
    return {}


class Connection:
    def __init__(self, endpoint: Endpoint, token: bytes, stop: threading.Event, emit):
        self.device_type = endpoint.device_type
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.settimeout(0.18)
        try:
            self.socket.connect((endpoint.ip, endpoint.port))
        except OSError:
            self.socket.close()
            raise
        self.crypto = CryptoSession(endpoint.public)
        self.token = token
        self.stop = stop
        self.emit = emit
        self.sequence = 1
        self.last_rx = time.monotonic()
        self.last_tx = self.last_rx
        self.state = {}
        self.authenticated = False

    def close(self):
        self.socket.close()

    def receive(self) -> tuple[int, int, bytes] | None:
        try:
            packet = self.socket.recv(4096)
        except TimeoutError:
            return None
        try:
            seq, kind, data = self.crypto.receive(packet)
        except ValueError:
            return None
        self.last_rx = time.monotonic()
        if kind == CMD and data:
            self.socket.send(self.crypto.send(seq, ACK, b""))
            if data[0] == HANDSHAKE and len(data) >= 22:
                if data[6:22] != self.token:
                    raise DeviceError("Чайник отклонил токен. Обнови ссылку из IQ Home.")
                self.authenticated = True
            if self.authenticated:
                changes = read_state(data)
                if changes:
                    self.state.update(changes)
                    self.emit("state", changes)
        return seq, kind, data

    def connect(self):
        self.socket.send(self.crypto.hello(self.token))
        deadline = time.monotonic() + 4
        while not self.stop.is_set() and time.monotonic() < deadline:
            self.receive()
            if self.authenticated:
                return
        raise DeviceError("Нет подтверждения авторизации от чайника")

    def command(self, code: int, value: bytes = b""):
        seq = self.sequence
        self.sequence = (seq + 1) & 255
        self.socket.send(self.crypto.send(seq, CMD, bytes([code]) + value))
        self.last_tx = time.monotonic()
        deadline = self.last_tx + 2.5
        while not self.stop.is_set() and time.monotonic() < deadline:
            response = self.receive()
            if response == (seq, ACK, b""):
                return
            if response and response[0] == seq and response[1] in (3, 255):
                raise DeviceError("Чайник отклонил команду")
        raise DeviceError("Чайник не подтвердил команду")


class DeviceWorker(threading.Thread):
    def __init__(self, mac: str, token: bytes, events: Queue, expected_type: int | None = None,
                 fallback: Endpoint | None = None):
        super().__init__(daemon=True, name="Syncleo")
        self.mac = mac
        self.expected_type = expected_type
        self.fallback = fallback
        self.token = token
        self.events = events
        self.requests = Queue()
        self.stop = threading.Event()
        self.online = threading.Event()

    def emit(self, kind, payload):
        self.events.put((kind, payload))

    def submit(self, request: Request) -> bool:
        if not self.online.is_set() or self.stop.is_set():
            return False
        self.requests.put(request)
        return True

    def _discard_requests(self):
        while True:
            try:
                request = self.requests.get_nowait()
            except Empty:
                return
            self.emit("result", (request, False, "Связь потеряна. Команда снята с очереди."))

    def _service(self, connection: Connection):
        while not self.stop.is_set():
            try:
                request = self.requests.get_nowait()
            except Empty:
                request = None
            if request:
                try:
                    validate_request(lookup(connection.device_type), request)
                    for command, data in request.commands:
                        if self.stop.is_set():
                            return
                        connection.command(command, data)
                except (DeviceError, OSError, ValueError) as exc:
                    self.emit("result", (request, False, str(exc)))
                else:
                    self.emit("result", (request, True, "Чайник подтвердил команду"))
            else:
                connection.receive()
            if time.monotonic() - connection.last_tx > 8:
                connection.command(PING)

    def run(self):
        if not self.token:
            self.emit("offline", "Добавь ссылку из IQ Home")
            return
        discovery = Zeroconf(ip_version=IPVersion.V4Only)
        try:
            while not self.stop.is_set():
                connection = None
                try:
                    self.emit("connecting", "Поиск чайника")
                    try:
                        endpoint = find_device(self.mac, discovery)
                    except (DeviceError, OSError):
                        if self.fallback is None:
                            raise
                        endpoint = self.fallback
                    if self.expected_type is not None and endpoint.device_type != self.expected_type:
                        raise DeviceError("Тип устройства в сети отличается от типа в ссылке")
                    if self.stop.is_set():
                        return
                    connection = Connection(endpoint, self.token, self.stop, self.emit)
                    connection.connect()
                    self.fallback = endpoint
                    self.expected_type = endpoint.device_type
                    self.online.set()
                    self.emit("online", endpoint)
                    self._service(connection)
                except (DeviceError, OSError) as exc:
                    self.emit("offline", str(exc))
                finally:
                    self.online.clear()
                    if connection is not None:
                        connection.close()
                    self._discard_requests()
                self.stop.wait(2.5)
        finally:
            discovery.close()
