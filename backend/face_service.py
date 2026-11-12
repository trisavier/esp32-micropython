"""OpenCV YuNet/SFace enrollment and recognition for Stage 6."""

from __future__ import annotations

from functools import lru_cache
from threading import Lock
from typing import Any, Sequence

import cv2
import numpy as np

from backend.attendance_service import (
    find_attendance_by_event_id,
    process_attendance,
)
from backend.config import get_settings
from backend.database import database_cursor
from backend.schemas import AttendanceEventInput, FaceRecognitionMetadata


EMBEDDING_DIMENSION = 128
MIN_ENROLLMENT_IMAGES = 3
MAX_ENROLLMENT_IMAGES = 5


class FaceServiceError(RuntimeError):
    """Base error translated to the versioned REST envelope."""

    code = "INTERNAL_ERROR"
    status_code = 500


class FaceValidationError(FaceServiceError):
    code = "VALIDATION_ERROR"
    status_code = 422


class FaceEmployeeNotFoundError(FaceServiceError):
    code = "EMPLOYEE_NOT_FOUND"
    status_code = 404


class FaceEmployeeInactiveError(FaceServiceError):
    code = "EMPLOYEE_INACTIVE"
    status_code = 409


class FaceDeviceNotFoundError(FaceServiceError):
    code = "DEVICE_NOT_FOUND"
    status_code = 404


class FaceDeviceInactiveError(FaceServiceError):
    code = "DEVICE_INACTIVE"
    status_code = 409


class NoFaceError(FaceServiceError):
    code = "NO_FACE"
    status_code = 422


class MultipleFacesError(FaceServiceError):
    code = "MULTIPLE_FACES"
    status_code = 422


class FaceNotRecognizedError(FaceServiceError):
    code = "NOT_RECOGNIZED"
    status_code = 404


class FaceModelUnavailableError(FaceServiceError):
    code = "FACE_MODEL_UNAVAILABLE"
    status_code = 503


class FaceModelDataError(FaceServiceError):
    code = "INTERNAL_ERROR"
    status_code = 500


class OpenCVFaceEngine:
    """Thread-safe wrapper around mutable YuNet and SFace OpenCV objects."""

    def __init__(self) -> None:
        settings = get_settings()
        missing = [
            path
            for path in (
                settings.face_detector_model,
                settings.face_recognizer_model,
            )
            if not path.is_file()
        ]
        if missing:
            raise FaceModelUnavailableError(
                "Face models are missing; run python -m backend.download_face_models"
            )
        if not hasattr(cv2, "FaceDetectorYN") or not hasattr(
            cv2, "FaceRecognizerSF"
        ):
            raise FaceModelUnavailableError(
                "Installed OpenCV does not provide FaceDetectorYN/FaceRecognizerSF"
            )
        try:
            self._detector = cv2.FaceDetectorYN.create(
                str(settings.face_detector_model),
                "",
                (320, 320),
                settings.face_detection_threshold,
                0.3,
                5000,
            )
            self._recognizer = cv2.FaceRecognizerSF.create(
                str(settings.face_recognizer_model),
                "",
            )
        except cv2.error as exc:
            raise FaceModelUnavailableError(
                "OpenCV could not load the configured face models"
            ) from exc
        self._lock = Lock()

    def extract_embedding(self, image_bytes: bytes) -> np.ndarray:
        """Decode one JPEG and return one normalized SFace embedding."""
        image = _decode_jpeg(image_bytes)
        height, width = image.shape[:2]
        with self._lock:
            try:
                self._detector.setInputSize((width, height))
                detection_result = self._detector.detect(image)
                faces = (
                    detection_result[1]
                    if isinstance(detection_result, tuple)
                    else detection_result
                )
                face_count = 0 if faces is None else len(faces)
                if face_count == 0:
                    raise NoFaceError("No face was detected in the JPEG")
                if face_count != 1:
                    raise MultipleFacesError(
                        f"Expected exactly one face, detected {face_count}"
                    )
                aligned = self._recognizer.alignCrop(image, faces[0])
                feature = self._recognizer.feature(aligned)
            except FaceServiceError:
                raise
            except cv2.error as exc:
                raise FaceModelDataError("Face inference failed") from exc
        return _normalize_embedding(feature)


def _decode_jpeg(image_bytes: bytes) -> np.ndarray:
    settings = get_settings()
    if not image_bytes:
        raise FaceValidationError("JPEG file is empty")
    if len(image_bytes) > settings.face_max_upload_bytes:
        raise FaceValidationError("JPEG exceeds FACE_MAX_UPLOAD_BYTES")
    if not image_bytes.startswith(b"\xff\xd8") or not image_bytes.endswith(b"\xff\xd9"):
        raise FaceValidationError("File is not a complete JPEG")
    encoded = np.frombuffer(image_bytes, dtype=np.uint8)
    image = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
    if image is None or image.size == 0:
        raise FaceValidationError("JPEG could not be decoded")
    height, width = image.shape[:2]
    if height * width > settings.face_max_image_pixels:
        raise FaceValidationError("Decoded JPEG exceeds FACE_MAX_IMAGE_PIXELS")
    return image


def _normalize_embedding(feature: Any) -> np.ndarray:
    embedding = np.asarray(feature, dtype=np.float32).reshape(-1).copy()
    if embedding.size != EMBEDDING_DIMENSION:
        raise FaceModelDataError(
            f"Expected {EMBEDDING_DIMENSION} embedding values, got {embedding.size}"
        )
    if not np.isfinite(embedding).all():
        raise FaceModelDataError("Embedding contains non-finite values")
    norm = float(np.linalg.norm(embedding))
    if norm <= 0:
        raise FaceModelDataError("Embedding has zero norm")
    return embedding / norm


def _deserialize_embedding(blob: bytes) -> np.ndarray:
    expected_bytes = EMBEDDING_DIMENSION * np.dtype(np.float32).itemsize
    if len(blob) != expected_bytes:
        raise FaceModelDataError("Stored face embedding has an invalid size")
    return _normalize_embedding(np.frombuffer(blob, dtype=np.float32))


@lru_cache(maxsize=1)
def get_face_engine() -> OpenCVFaceEngine:
    """Lazily load the two ONNX models once per backend process."""
    return OpenCVFaceEngine()


def extract_face_embedding(image_bytes: bytes) -> np.ndarray:
    """Extraction seam kept small so transaction tests can avoid real photos."""
    return get_face_engine().extract_embedding(image_bytes)


def _require_employee(cursor: Any, employee_id: int, *, for_update: bool) -> None:
    query = "SELECT id, active FROM employees WHERE id = %s"
    if for_update:
        query += " FOR UPDATE"
    cursor.execute(query, (employee_id,))
    employee = cursor.fetchone()
    if employee is None:
        raise FaceEmployeeNotFoundError(f"Employee {employee_id} does not exist")
    if not employee["active"]:
        raise FaceEmployeeInactiveError(f"Employee {employee_id} is inactive")


def _require_device(device_id: str) -> None:
    with database_cursor() as cursor:
        cursor.execute(
            "SELECT active FROM devices WHERE device_id = %s",
            (device_id,),
        )
        device = cursor.fetchone()
    if device is None:
        raise FaceDeviceNotFoundError(f"Device {device_id!r} does not exist")
    if not device["active"]:
        raise FaceDeviceInactiveError(f"Device {device_id!r} is inactive")


def enroll_face(employee_id: int, images: Sequence[bytes]) -> dict[str, Any]:
    """Replace one employee's active profiles using three to five JPEGs."""
    if not MIN_ENROLLMENT_IMAGES <= len(images) <= MAX_ENROLLMENT_IMAGES:
        raise FaceValidationError("Enrollment requires between 3 and 5 JPEG files")

    with database_cursor() as cursor:
        _require_employee(cursor, employee_id, for_update=False)

    embeddings = [extract_face_embedding(image) for image in images]
    settings = get_settings()
    with database_cursor(commit=True) as cursor:
        _require_employee(cursor, employee_id, for_update=True)
        cursor.execute(
            "UPDATE face_profiles SET active = FALSE "
            "WHERE employee_id = %s AND active = TRUE",
            (employee_id,),
        )
        cursor.executemany(
            """
            INSERT INTO face_profiles (employee_id, embedding, model_name, active)
            VALUES (%s, %s, %s, TRUE)
            """,
            [
                (employee_id, embedding.astype(np.float32).tobytes(), settings.face_model_name)
                for embedding in embeddings
            ],
        )

    return {
        "employee_id": employee_id,
        "model_name": settings.face_model_name,
        "accepted_images": len(embeddings),
        "profile_active": True,
    }


def delete_face_profiles(employee_id: int) -> dict[str, int]:
    """Idempotently deactivate active profiles without deleting the employee."""
    with database_cursor(commit=True) as cursor:
        _require_employee(cursor, employee_id, for_update=True)
        cursor.execute(
            "UPDATE face_profiles SET active = FALSE "
            "WHERE employee_id = %s AND active = TRUE",
            (employee_id,),
        )
        deleted_profiles = int(cursor.rowcount)
    return {"employee_id": employee_id, "deleted_profiles": deleted_profiles}


def _match_employee(query_embedding: np.ndarray) -> tuple[int, float]:
    settings = get_settings()
    with database_cursor() as cursor:
        cursor.execute(
            """
            SELECT fp.employee_id, fp.embedding
            FROM face_profiles AS fp
            JOIN employees AS e ON e.id = fp.employee_id
            WHERE fp.active = TRUE
              AND fp.model_name = %s
              AND e.active = TRUE
            """,
            (settings.face_model_name,),
        )
        profiles = cursor.fetchall()
    if not profiles:
        raise FaceNotRecognizedError("No active face profile matched the JPEG")

    best_employee_id: int | None = None
    best_score = -1.0
    for profile in profiles:
        stored = _deserialize_embedding(profile["embedding"])
        score = float(np.dot(query_embedding, stored))
        if score > best_score:
            best_employee_id = int(profile["employee_id"])
            best_score = score

    if best_employee_id is None or best_score < settings.face_recognition_threshold:
        raise FaceNotRecognizedError("Face was not recognized")
    return best_employee_id, min(1.0, max(0.0, best_score))


def recognize_face(
    metadata: FaceRecognitionMetadata,
    image_bytes: bytes,
) -> dict[str, Any]:
    """Recognize one face and delegate all attendance rules to AttendanceService."""
    event_id = str(metadata.event_id)
    existing = find_attendance_by_event_id(event_id)
    if existing is not None:
        if existing["source"] != "face" or existing["device_id"] != metadata.device_id:
            raise FaceValidationError(
                "event_id is already associated with another attendance request"
            )
        return existing

    _require_device(metadata.device_id)
    query_embedding = extract_face_embedding(image_bytes)
    employee_id, confidence = _match_employee(query_embedding)
    result = process_attendance(
        AttendanceEventInput(
            event_id=metadata.event_id,
            employee_id=employee_id,
            device_id=metadata.device_id,
            source="face",
            confidence=confidence,
        )
    )
    if result["source"] != "face" or result["device_id"] != metadata.device_id:
        raise FaceValidationError(
            "event_id is already associated with another attendance request"
        )
    return result
