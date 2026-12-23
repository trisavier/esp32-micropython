"""Bounded LAN proxy for ESP32 camera snapshots and recognition commands."""

from __future__ import annotations

from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException
from ipaddress import IPv4Address, ip_address
import socket
from threading import Lock

import cv2
import numpy as np

from backend.config import get_settings
from backend.face_service import ROTATION_CODES, rotate_image


ALLOWED_DEVICE_PATHS = frozenset(
    {"/health", "/snapshot", "/recognize", "/preview/start", "/preview/stop"}
)
MAX_DEVICE_RESPONSE_BYTES = 6 * 1024 * 1024


class CameraDeviceError(RuntimeError):
    """Safe error returned when the local ESP32 cannot be reached or validated."""

    code = "CAMERA_DEVICE_UNAVAILABLE"
    status_code = 503


class CameraDeviceValidationError(CameraDeviceError):
    code = "CAMERA_DEVICE_INVALID"
    status_code = 422


class CameraDeviceProtocolError(CameraDeviceError):
    code = "CAMERA_DEVICE_PROTOCOL_ERROR"
    status_code = 502


@dataclass(frozen=True, slots=True)
class CameraDeviceResponse:
    status_code: int
    content_type: str
    body: bytes


@dataclass(slots=True)
class _PooledConnection:
    connection: HTTPConnection
    lock: Lock


_CONNECTION_POOL_LOCK = Lock()
_CONNECTION_POOL: dict[tuple[str, int], _PooledConnection] = {}


def _connection_for(host: str, port: int, timeout: int) -> _PooledConnection:
    key = (host, port)
    with _CONNECTION_POOL_LOCK:
        pooled = _CONNECTION_POOL.get(key)
        if pooled is None:
            pooled = _PooledConnection(
                connection=HTTPConnection(host, port, timeout=timeout),
                lock=Lock(),
            )
            _CONNECTION_POOL[key] = pooled
        return pooled


def _reset_connection(
    pooled: _PooledConnection,
    host: str,
    port: int,
    timeout: int,
) -> None:
    pooled.connection.close()
    pooled.connection = HTTPConnection(host, port, timeout=timeout)


def normalize_device_host(device_host: str) -> str:
    """Accept one private IPv4 address and reject arbitrary SSRF destinations."""
    value = device_host.strip()
    try:
        address = ip_address(value)
    except ValueError as exc:
        raise CameraDeviceValidationError(
            "device_host must be a private IPv4 address"
        ) from exc
    if not isinstance(address, IPv4Address) or not (
        address.is_private or address.is_loopback
    ):
        raise CameraDeviceValidationError(
            "device_host must be a private IPv4 address"
        )
    return str(address)


def request_camera_device(
    device_host: str,
    path: str,
    *,
    method: str = "GET",
) -> CameraDeviceResponse:
    """Forward one fixed-path request without persisting the response body."""
    host = normalize_device_host(device_host)
    if path not in ALLOWED_DEVICE_PATHS:
        raise CameraDeviceValidationError("Unsupported camera device path")
    if method not in {"GET", "POST"}:
        raise CameraDeviceValidationError("Unsupported camera device method")

    settings = get_settings()
    timeout_seconds = (
        settings.device_recognize_timeout_seconds
        if path == "/recognize"
        else settings.device_http_timeout_seconds
    )
    port = settings.device_http_port
    pooled = _connection_for(host, port, timeout_seconds)
    max_attempts = 1 if path == "/recognize" else 2
    with pooled.lock:
        if path == "/recognize":
            # Recognition is deliberately never retried because the ESP32
            # creates an event UUID after accepting this command.  Start it on
            # a fresh socket so an expired preview keep-alive connection cannot
            # consume the only safe attempt.
            _reset_connection(pooled, host, port, timeout_seconds)
        for attempt in range(max_attempts):
            response = None
            try:
                pooled.connection.timeout = timeout_seconds
                if pooled.connection.sock is not None:
                    pooled.connection.sock.settimeout(timeout_seconds)
                pooled.connection.request(method, path, headers={"Accept": "*/*"})
                response = pooled.connection.getresponse()
                body = response.read(MAX_DEVICE_RESPONSE_BYTES + 1)
                if len(body) > MAX_DEVICE_RESPONSE_BYTES:
                    _reset_connection(pooled, host, port, timeout_seconds)
                    raise CameraDeviceProtocolError("ESP32 response is too large")
                content_type = response.headers.get_content_type()
                status_code = int(response.status)
                break
            except CameraDeviceProtocolError:
                raise
            except (HTTPException, TimeoutError, socket.timeout, OSError) as exc:
                _reset_connection(pooled, host, port, timeout_seconds)
                if attempt + 1 < max_attempts:
                    continue
                raise CameraDeviceError(
                    "ESP32 camera did not respond before the timeout"
                ) from exc
            finally:
                if response is not None:
                    response.close()

    if path == "/snapshot" and status_code == 200:
        if content_type != "image/jpeg" or len(body) < 4:
            raise CameraDeviceProtocolError("ESP32 did not return a JPEG snapshot")
        if body[:2] != b"\xff\xd8" or body[-2:] != b"\xff\xd9":
            raise CameraDeviceProtocolError("ESP32 returned an incomplete JPEG")

    if path != "/snapshot" and content_type != "application/json":
        raise CameraDeviceProtocolError("ESP32 did not return JSON")

    return CameraDeviceResponse(
        status_code=status_code,
        content_type=content_type,
        body=body,
    )


def rotate_jpeg_snapshot(image_bytes: bytes, rotation_deg: int) -> bytes:
    """Rotate one in-memory JPEG clockwise by 0, 90, 180, or 270 degrees."""
    if rotation_deg == 0:
        return image_bytes
    if rotation_deg not in ROTATION_CODES:
        raise CameraDeviceValidationError(
            "CAMERA_DEVICE_ROTATION_DEG must be one of: 0, 90, 180, 270"
        )
    encoded = np.frombuffer(image_bytes, dtype=np.uint8)
    image = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
    if image is None or image.size == 0:
        raise CameraDeviceProtocolError("ESP32 returned an unreadable JPEG snapshot")
    rotated = rotate_image(image, rotation_deg)
    ok, output = cv2.imencode(".jpg", rotated, [int(cv2.IMWRITE_JPEG_QUALITY), 95])
    if not ok:
        raise CameraDeviceProtocolError("Failed to encode rotated JPEG snapshot")
    return output.tobytes()


def fetch_camera_snapshot(device_host: str) -> CameraDeviceResponse:
    """Fetch one ESP32 snapshot and apply configured device rotation in RAM."""
    response = request_camera_device(device_host, "/snapshot")
    rotation_deg = get_settings().camera_device_rotation_deg
    if response.status_code != 200 or rotation_deg == 0:
        return response
    return CameraDeviceResponse(
        status_code=response.status_code,
        content_type=response.content_type,
        body=rotate_jpeg_snapshot(response.body, rotation_deg),
    )
