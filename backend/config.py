"""Load backend settings from environment variables and the local ``.env`` file."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import time
from functools import lru_cache
import os
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env", override=False)


def _read_int(name: str, default: int, *, minimum: int, maximum: int) -> int:
    raw_value = os.getenv(name, str(default)).strip()
    try:
        value = int(raw_value)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


def _read_time(name: str, default: str) -> time:
    raw_value = os.getenv(name, default).strip()
    try:
        return time.fromisoformat(raw_value)
    except ValueError as exc:
        raise ValueError(f"{name} must use HH:MM or HH:MM:SS format") from exc


def _read_float(
    name: str,
    default: float,
    *,
    minimum: float,
    maximum: float,
) -> float:
    raw_value = os.getenv(name, str(default)).strip()
    try:
        value = float(raw_value)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number") from exc
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


def _read_path(name: str, default: str) -> Path:
    raw_value = os.getenv(name, default).strip() or default
    path = Path(raw_value)
    return path if path.is_absolute() else PROJECT_ROOT / path


def _read_bool(name: str, default: bool) -> bool:
    raw_value = os.getenv(name, str(default)).strip().lower()
    if raw_value in {"1", "true", "yes", "on"}:
        return True
    if raw_value in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be true or false")


def _read_choice(name: str, default: str, choices: set[str]) -> str:
    value = os.getenv(name, default).strip().lower() or default
    if value not in choices:
        allowed = ", ".join(sorted(choices))
        raise ValueError(f"{name} must be one of: {allowed}")
    return value


def _read_rotation_deg(name: str, default: int) -> int:
    value = _read_int(name, default, minimum=0, maximum=270)
    if value not in {0, 90, 180, 270}:
        raise ValueError(f"{name} must be one of: 0, 90, 180, 270")
    return value


@dataclass(frozen=True, slots=True)
class Settings:
    """Validated runtime configuration used by the backend."""

    app_env: str
    app_host: str
    app_port: int
    app_timezone: str
    storage_backend: str
    sqlite_path: Path
    apps_script_url: str
    apps_script_token: str = field(repr=False)
    apps_script_timeout_seconds: int
    store_face_images: bool
    shift_start: time
    shift_end: time
    duplicate_window_seconds: int
    mqtt_enabled: bool
    mqtt_host: str
    mqtt_port: int
    mqtt_username: str
    mqtt_password: str = field(repr=False)
    mqtt_keepalive_seconds: int
    mqtt_worker_count: int
    face_detector_model: Path
    face_recognizer_model: Path
    face_recognizer_kind: str
    face_model_name: str
    face_detection_threshold: float
    face_recognition_threshold: float
    face_cache_ttl_seconds: int
    face_max_upload_bytes: int
    face_max_image_pixels: int
    device_http_port: int
    device_http_timeout_seconds: int
    device_recognize_timeout_seconds: int
    camera_device_rotation_deg: int

    @classmethod
    def from_environment(cls) -> "Settings":
        """Build settings without printing or exposing secret values."""
        return cls(
            app_env=os.getenv("APP_ENV", "development").strip() or "development",
            app_host=os.getenv("APP_HOST", "0.0.0.0").strip() or "0.0.0.0",
            app_port=_read_int("APP_PORT", 8000, minimum=1, maximum=65535),
            app_timezone=(
                os.getenv("APP_TIMEZONE", "Asia/Ho_Chi_Minh").strip()
                or "Asia/Ho_Chi_Minh"
            ),
            storage_backend=_read_choice(
                "STORAGE_BACKEND",
                "sqlite",
                {"google_sheets", "sqlite"},
            ),
            sqlite_path=_read_path("SQLITE_PATH", "data/smart-attendance.sqlite3"),
            apps_script_url=os.getenv("APPS_SCRIPT_URL", "").strip(),
            apps_script_token=os.getenv("APPS_SCRIPT_TOKEN", ""),
            apps_script_timeout_seconds=_read_int(
                "APPS_SCRIPT_TIMEOUT_SECONDS",
                10,
                minimum=1,
                maximum=60,
            ),
            store_face_images=_read_bool("STORE_FACE_IMAGES", False),
            shift_start=_read_time("SHIFT_START", "08:00"),
            shift_end=_read_time("SHIFT_END", "17:00"),
            duplicate_window_seconds=_read_int(
                "DUPLICATE_WINDOW_SECONDS", 30, minimum=1, maximum=3600
            ),
            mqtt_enabled=_read_bool("MQTT_ENABLED", False),
            mqtt_host=os.getenv("MQTT_HOST", "127.0.0.1").strip() or "127.0.0.1",
            mqtt_port=_read_int("MQTT_PORT", 1883, minimum=1, maximum=65535),
            mqtt_username=os.getenv("MQTT_USERNAME", "").strip(),
            mqtt_password=os.getenv("MQTT_PASSWORD", ""),
            mqtt_keepalive_seconds=_read_int(
                "MQTT_KEEPALIVE_SECONDS", 30, minimum=10, maximum=300
            ),
            mqtt_worker_count=_read_int(
                "MQTT_WORKER_COUNT", 2, minimum=1, maximum=8
            ),
            face_detector_model=_read_path(
                "FACE_DETECTOR_MODEL",
                "backend/models/face_detection_yunet_2023mar.onnx",
            ),
            face_recognizer_model=_read_path(
                "FACE_RECOGNIZER_MODEL",
                "backend/models/face_recognition_sface_2021dec.onnx",
            ),
            face_recognizer_kind=_read_choice(
                "FACE_RECOGNIZER_KIND", "sface", {"sface", "arcface"}
            ),
            face_model_name=(
                os.getenv("FACE_MODEL_NAME", "opencv-sface-2021dec").strip()
                or "opencv-sface-2021dec"
            ),
            face_detection_threshold=_read_float(
                "FACE_DETECTION_THRESHOLD",
                0.70,
                minimum=0.0,
                maximum=1.0,
            ),
            face_recognition_threshold=_read_float(
                "FACE_RECOGNITION_THRESHOLD",
                0.363,
                minimum=0.0,
                maximum=1.0,
            ),
            face_cache_ttl_seconds=_read_int(
                "FACE_CACHE_TTL_SECONDS",
                300,
                minimum=1,
                maximum=3600,
            ),
            face_max_upload_bytes=_read_int(
                "FACE_MAX_UPLOAD_BYTES",
                5 * 1024 * 1024,
                minimum=1024,
                maximum=50 * 1024 * 1024,
            ),
            face_max_image_pixels=_read_int(
                "FACE_MAX_IMAGE_PIXELS",
                12_000_000,
                minimum=320 * 240,
                maximum=100_000_000,
            ),
            device_http_port=_read_int(
                "DEVICE_HTTP_PORT",
                8080,
                minimum=1,
                maximum=65535,
            ),
            device_http_timeout_seconds=_read_int(
                "DEVICE_HTTP_TIMEOUT_SECONDS",
                8,
                minimum=1,
                maximum=60,
            ),
            device_recognize_timeout_seconds=_read_int(
                "DEVICE_RECOGNIZE_TIMEOUT_SECONDS",
                45,
                minimum=10,
                maximum=120,
            ),
            camera_device_rotation_deg=_read_rotation_deg(
                "CAMERA_DEVICE_ROTATION_DEG",
                0,
            ),
        )

    def validate_apps_script_credentials(self) -> None:
        """Reject placeholders or an invalid Apps Script deployment URL."""
        parsed = urlparse(self.apps_script_url)
        if (
            parsed.scheme != "https"
            or parsed.hostname != "script.google.com"
            or not parsed.path.startswith("/macros/s/")
            or not parsed.path.endswith("/exec")
            or "YOUR_DEPLOYMENT_ID" in parsed.path
        ):
            raise ValueError(
                "APPS_SCRIPT_URL must be an HTTPS Apps Script /macros/s/.../exec URL"
            )
        token = self.apps_script_token.strip()
        if not token or token == "YOUR_RANDOM_SECRET_TOKEN" or len(token) < 24:
            raise ValueError(
                "APPS_SCRIPT_TOKEN must be a non-placeholder secret of at least 24 characters"
            )

    def validate_selected_storage(self) -> None:
        """Only the remote adapter needs Google credentials."""
        if self.storage_backend == "google_sheets":
            self.validate_apps_script_credentials()
        elif self.sqlite_path.is_dir():
            raise ValueError("SQLITE_PATH must identify a database file")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return one immutable settings object for the process lifetime."""
    return Settings.from_environment()
