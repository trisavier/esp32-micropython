"""Load backend settings from environment variables and the local ``.env`` file."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import time
from functools import lru_cache
import os
from pathlib import Path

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


@dataclass(frozen=True, slots=True)
class Settings:
    """Validated runtime configuration used by the backend."""

    app_env: str
    app_host: str
    app_port: int
    app_timezone: str
    mysql_host: str
    mysql_port: int
    mysql_database: str
    mysql_user: str
    mysql_password: str
    mysql_pool_size: int
    mysql_connect_timeout_seconds: int
    mysql_session_time_zone: str
    shift_start: time
    shift_end: time
    duplicate_window_seconds: int
    face_detector_model: Path
    face_recognizer_model: Path
    face_model_name: str
    face_detection_threshold: float
    face_recognition_threshold: float
    face_max_upload_bytes: int
    face_max_image_pixels: int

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
            mysql_host=os.getenv("MYSQL_HOST", "127.0.0.1").strip() or "127.0.0.1",
            mysql_port=_read_int("MYSQL_PORT", 3306, minimum=1, maximum=65535),
            mysql_database=(
                os.getenv("MYSQL_DATABASE", "smart_attendance").strip()
                or "smart_attendance"
            ),
            mysql_user=os.getenv("MYSQL_USER", "YOUR_MYSQL_USER").strip(),
            mysql_password=os.getenv("MYSQL_PASSWORD", "YOUR_MYSQL_PASSWORD"),
            mysql_pool_size=_read_int(
                "MYSQL_POOL_SIZE", 5, minimum=1, maximum=32
            ),
            mysql_connect_timeout_seconds=_read_int(
                "MYSQL_CONNECT_TIMEOUT_SECONDS", 5, minimum=1, maximum=60
            ),
            mysql_session_time_zone=(
                os.getenv("MYSQL_SESSION_TIME_ZONE", "+07:00").strip() or "+07:00"
            ),
            shift_start=_read_time("SHIFT_START", "08:00"),
            shift_end=_read_time("SHIFT_END", "17:00"),
            duplicate_window_seconds=_read_int(
                "DUPLICATE_WINDOW_SECONDS", 30, minimum=1, maximum=3600
            ),
            face_detector_model=_read_path(
                "FACE_DETECTOR_MODEL",
                "backend/models/face_detection_yunet_2023mar.onnx",
            ),
            face_recognizer_model=_read_path(
                "FACE_RECOGNIZER_MODEL",
                "backend/models/face_recognition_sface_2021dec.onnx",
            ),
            face_model_name=(
                os.getenv("FACE_MODEL_NAME", "opencv-sface-2021dec").strip()
                or "opencv-sface-2021dec"
            ),
            face_detection_threshold=_read_float(
                "FACE_DETECTION_THRESHOLD",
                0.90,
                minimum=0.0,
                maximum=1.0,
            ),
            face_recognition_threshold=_read_float(
                "FACE_RECOGNITION_THRESHOLD",
                0.363,
                minimum=0.0,
                maximum=1.0,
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
        )

    def validate_database_credentials(self) -> None:
        """Reject untouched example credentials before opening a connection."""
        if not self.mysql_user or self.mysql_user == "YOUR_MYSQL_USER":
            raise ValueError("MYSQL_USER is not configured in .env")
        if self.mysql_password == "YOUR_MYSQL_PASSWORD":
            raise ValueError("MYSQL_PASSWORD is not configured in .env")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return one immutable settings object for the process lifetime."""
    return Settings.from_environment()
