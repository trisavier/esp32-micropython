"""OpenCV YuNet/SFace enrollment and recognition backed by Apps Script."""

from __future__ import annotations

import base64
import binascii
from collections import OrderedDict
from functools import lru_cache
from threading import Lock, RLock
from time import monotonic
from typing import Any, Callable, Sequence, TypeVar
from uuid import uuid4

import cv2
import numpy as np

from backend.attendance_service import process_attendance
from backend.config import get_settings
from backend.schemas import AttendanceEventInput, FaceRecognitionMetadata
from backend.sheets_repository import (
    SheetsRepository,
    SheetsRepositoryConnectionError,
    SheetsRepositoryProtocolError,
    SheetsRepositoryResponseError,
)


EMBEDDING_DIMENSION = 128
EMBEDDING_BYTES = EMBEDDING_DIMENSION * np.dtype("<f4").itemsize
MIN_ENROLLMENT_IMAGES = 3
MAX_ENROLLMENT_IMAGES = 5
ResultT = TypeVar("ResultT")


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


class FaceNotRecognizedError(FaceServiceError):
    code = "NOT_RECOGNIZED"
    status_code = 404


class NoFaceError(FaceServiceError):
    code = "NO_FACE"
    status_code = 422


class MultipleFacesError(FaceServiceError):
    code = "MULTIPLE_FACES"
    status_code = 422


class FaceModelUnavailableError(FaceServiceError):
    code = "FACE_MODEL_UNAVAILABLE"
    status_code = 503


class FaceStorageUnavailableError(FaceServiceError):
    code = "STORAGE_UNAVAILABLE"
    status_code = 503


class FaceModelDataError(FaceServiceError):
    code = "INTERNAL_ERROR"
    status_code = 500


REPOSITORY_ERRORS: dict[str, type[FaceServiceError]] = {
    "VALIDATION_ERROR": FaceValidationError,
    "EMPLOYEE_NOT_FOUND": FaceEmployeeNotFoundError,
    "EMPLOYEE_INACTIVE": FaceEmployeeInactiveError,
    "DEVICE_NOT_FOUND": FaceDeviceNotFoundError,
    "DEVICE_INACTIVE": FaceDeviceInactiveError,
}


class OpenCVFaceEngine:
    """Thread-safe wrapper around mutable YuNet and SFace OpenCV objects."""

    def __init__(self) -> None:
        settings = get_settings()
        missing = [
            path
            for path in (settings.face_detector_model, settings.face_recognizer_model)
            if not path.is_file()
        ]
        if missing:
            raise FaceModelUnavailableError(
                "Face models are missing; run python -m backend.download_face_models"
            )
        if not hasattr(cv2, "FaceDetectorYN") or not hasattr(cv2, "FaceRecognizerSF"):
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
                str(settings.face_recognizer_model), ""
            )
        except cv2.error as exc:
            raise FaceModelUnavailableError(
                "OpenCV could not load the configured face models"
            ) from exc
        self._lock = Lock()

    def extract_embedding(
        self, image_bytes: bytes, *, center_region: bool = False
    ) -> np.ndarray:
        """Decode one supported image and return one normalized SFace embedding."""
        image = _decode_image(image_bytes)
        if center_region:
            image = _center_scan_region(image)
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


def _repository() -> SheetsRepository:
    """Return a fresh stateless Apps Script client; kept as a test seam."""
    return SheetsRepository()


def _call_repository(callback: Callable[[SheetsRepository], ResultT]) -> ResultT:
    try:
        return callback(_repository())
    except SheetsRepositoryResponseError as exc:
        error_type = REPOSITORY_ERRORS.get(exc.code, FaceServiceError)
        raise error_type(exc.message) from exc
    except (
        SheetsRepositoryConnectionError,
        SheetsRepositoryProtocolError,
        ValueError,
    ) as exc:
        raise FaceStorageUnavailableError(
            "Google Sheets face persistence is currently unavailable"
        ) from exc


def _decode_image(image_bytes: bytes) -> np.ndarray:
    """Decode common image formats through OpenCV without trusting file suffixes."""
    settings = get_settings()
    if not image_bytes:
        raise FaceValidationError("Image file is empty")
    if len(image_bytes) > settings.face_max_upload_bytes:
        raise FaceValidationError("Image exceeds FACE_MAX_UPLOAD_BYTES")
    encoded = np.frombuffer(image_bytes, dtype=np.uint8)
    image = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
    # Some phone/export tools omit the JPEG EOI marker even though OpenCV can
    # still decode the pixels after the marker is restored.
    if image is None and image_bytes.startswith(b"\xff\xd8") and not image_bytes.endswith(b"\xff\xd9"):
        repaired = np.frombuffer(image_bytes + b"\xff\xd9", dtype=np.uint8)
        image = cv2.imdecode(repaired, cv2.IMREAD_COLOR)
    if image is None or image.size == 0:
        raise FaceValidationError(
            "Unsupported or invalid image. Use JPG, PNG, WEBP or BMP."
        )
    height, width = image.shape[:2]
    if height * width > settings.face_max_image_pixels:
            raise FaceValidationError("Decoded image exceeds FACE_MAX_IMAGE_PIXELS")
    return image


def _center_scan_region(image: np.ndarray) -> np.ndarray:
    """Use the central 70% of each dimension (49% of the image area)."""
    height, width = image.shape[:2]
    region_width = max(1, width * 7 // 10)
    region_height = max(1, height * 7 // 10)
    left = (width - region_width) // 2
    top = (height - region_height) // 2
    return np.ascontiguousarray(
        image[top : top + region_height, left : left + region_width]
    )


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
    return np.asarray(embedding / norm, dtype=np.float32)


def serialize_embedding_base64(feature: Any) -> str:
    """Encode one normalized 128-float vector as little-endian float32 Base64."""
    embedding = np.asarray(feature, dtype=np.float32).reshape(-1).copy()
    if embedding.size != EMBEDDING_DIMENSION:
        raise FaceModelDataError("Face embedding has an invalid dimension")
    if not np.isfinite(embedding).all():
        raise FaceModelDataError("Embedding contains non-finite values")
    norm = float(np.linalg.norm(embedding))
    if norm <= 0:
        raise FaceModelDataError("Embedding has zero norm")
    if not np.isclose(norm, 1.0, rtol=1e-5, atol=1e-6):
        embedding = np.asarray(embedding / norm, dtype=np.float32)
    raw = np.asarray(embedding, dtype="<f4").tobytes(order="C")
    if len(raw) != EMBEDDING_BYTES:
        raise FaceModelDataError("Face embedding serialization has an invalid size")
    return base64.b64encode(raw).decode("ascii")


def deserialize_embedding_base64(value: Any) -> np.ndarray:
    """Strictly decode and validate one stored little-endian SFace vector."""
    if not isinstance(value, str) or not value:
        raise FaceModelDataError("Stored face embedding is not Base64 text")
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise FaceModelDataError("Stored face embedding is invalid Base64") from exc
    if len(raw) != EMBEDDING_BYTES:
        raise FaceModelDataError("Stored face embedding has an invalid size")
    embedding = np.frombuffer(raw, dtype="<f4").astype(np.float32, copy=True)
    if not np.isfinite(embedding).all():
        raise FaceModelDataError("Stored face embedding contains non-finite values")
    norm = float(np.linalg.norm(embedding))
    if not np.isclose(norm, 1.0, rtol=1e-4, atol=1e-5):
        raise FaceModelDataError("Stored face embedding is not normalized")
    embedding.setflags(write=False)
    return embedding


@lru_cache(maxsize=1)
def get_face_engine() -> OpenCVFaceEngine:
    """Lazily load the two ONNX models once per backend process."""
    return OpenCVFaceEngine()


def extract_face_embedding(
    image_bytes: bytes, *, center_region: bool = False
) -> np.ndarray:
    """Extraction seam kept small so service tests can avoid real photos."""
    return get_face_engine().extract_embedding(
        image_bytes, center_region=center_region
    )


_PROFILE_CACHE_LOCK = RLock()
_PROFILE_CACHE_MODEL: str | None = None
_PROFILE_CACHE_EXPIRES_AT = 0.0
_PROFILE_CACHE: tuple[tuple[int, np.ndarray], ...] = ()
_EVENT_CACHE_LOCK = RLock()
_EVENT_CACHE_MAX_ITEMS = 128
_EVENT_CACHE: OrderedDict[str, dict[str, Any]] = OrderedDict()


def clear_face_profile_cache() -> None:
    """Invalidate the process-local active profile cache."""
    global _PROFILE_CACHE_MODEL, _PROFILE_CACHE_EXPIRES_AT, _PROFILE_CACHE
    with _PROFILE_CACHE_LOCK:
        _PROFILE_CACHE_MODEL = None
        _PROFILE_CACHE_EXPIRES_AT = 0.0
        _PROFILE_CACHE = ()


def clear_face_event_cache() -> None:
    """Clear process-local replay results; Apps Script remains authoritative."""
    with _EVENT_CACHE_LOCK:
        _EVENT_CACHE.clear()


def _cached_event(event_id: str) -> dict[str, Any] | None:
    with _EVENT_CACHE_LOCK:
        result = _EVENT_CACHE.get(event_id)
        if result is None:
            return None
        _EVENT_CACHE.move_to_end(event_id)
        return dict(result)


def _cache_event(event_id: str, result: dict[str, Any]) -> None:
    with _EVENT_CACHE_LOCK:
        _EVENT_CACHE[event_id] = dict(result)
        _EVENT_CACHE.move_to_end(event_id)
        while len(_EVENT_CACHE) > _EVENT_CACHE_MAX_ITEMS:
            _EVENT_CACHE.popitem(last=False)


def _active_profiles() -> tuple[tuple[int, np.ndarray], ...]:
    global _PROFILE_CACHE_MODEL, _PROFILE_CACHE_EXPIRES_AT, _PROFILE_CACHE
    settings = get_settings()
    now = monotonic()
    with _PROFILE_CACHE_LOCK:
        if (
            _PROFILE_CACHE_MODEL == settings.face_model_name
            and now < _PROFILE_CACHE_EXPIRES_AT
        ):
            return _PROFILE_CACHE

        result = _call_repository(
            lambda repository: repository.list_active_face_profiles(
                model_name=settings.face_model_name
            )
        )
        try:
            items = result["items"]
            if not isinstance(items, list):
                raise TypeError("items is not a list")
            loaded: list[tuple[int, np.ndarray]] = []
            for item in items:
                employee_id = int(item["employee_id"])
                if employee_id < 1 or str(item["model_name"]) != settings.face_model_name:
                    raise ValueError("invalid active face record")
                loaded.append(
                    (employee_id, deserialize_embedding_base64(item["embedding_base64"]))
                )
        except (KeyError, TypeError, ValueError) as exc:
            raise FaceModelDataError(
                "Apps Script returned invalid active face profiles"
            ) from exc

        _PROFILE_CACHE = tuple(loaded)
        _PROFILE_CACHE_MODEL = settings.face_model_name
        _PROFILE_CACHE_EXPIRES_AT = now + settings.face_cache_ttl_seconds
        return _PROFILE_CACHE


def warm_face_runtime() -> dict[str, int]:
    """Load ONNX models and active profiles while the operator aligns a face."""
    get_face_engine()
    return {"active_profiles": len(_active_profiles())}


def _require_employee_active(employee_id: int) -> None:
    employee = _call_repository(lambda repository: repository.get_employee(employee_id))
    if not bool(employee.get("active")):
        raise FaceEmployeeInactiveError(f"Employee {employee_id} is inactive")


def enroll_face(employee_id: int, images: Sequence[bytes]) -> dict[str, Any]:
    """Replace one employee's active profiles using three to five images."""
    if not MIN_ENROLLMENT_IMAGES <= len(images) <= MAX_ENROLLMENT_IMAGES:
        raise FaceValidationError("Enrollment requires between 3 and 5 image files")

    _require_employee_active(employee_id)
    embeddings: list[np.ndarray] = []
    for index, image in enumerate(images, start=1):
        try:
            embeddings.append(extract_face_embedding(image))
        except (NoFaceError, MultipleFacesError) as exc:
            raise type(exc)(
                f"Enrollment image {index}/{len(images)}: {exc}"
            ) from exc
    settings = get_settings()
    enrollment_id = str(uuid4())
    profiles = [
        {
            "profile_id": str(uuid4()),
            "profile_index": index,
            "embedding_base64": serialize_embedding_base64(embedding),
        }
        for index, embedding in enumerate(embeddings, start=1)
    ]
    result = _call_repository(
        lambda repository: repository.replace_face_profiles(
            employee_id=employee_id,
            enrollment_id=enrollment_id,
            model_name=settings.face_model_name,
            profiles=profiles,
            request_id=str(uuid4()),
        )
    )
    clear_face_profile_cache()
    try:
        return {
            "employee_id": int(result["employee_id"]),
            "model_name": str(result["model_name"]),
            "accepted_images": int(result["accepted_images"]),
            "profile_active": bool(result["profile_active"]),
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise FaceServiceError(
            "Apps Script returned an invalid face enrollment result"
        ) from exc


def delete_face_profiles(employee_id: int) -> dict[str, int]:
    """Idempotently clear the active pointer without deleting audit rows."""
    result = _call_repository(
        lambda repository: repository.delete_face_profiles(
            employee_id, request_id=str(uuid4())
        )
    )
    clear_face_profile_cache()
    try:
        return {
            "employee_id": int(result["employee_id"]),
            "deleted_profiles": int(result["deleted_profiles"]),
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise FaceServiceError(
            "Apps Script returned an invalid face deletion result"
        ) from exc


def _match_employee(query_embedding: np.ndarray) -> tuple[int, float]:
    settings = get_settings()
    profiles = _active_profiles()
    if not profiles:
        raise FaceNotRecognizedError("No active face profile matched the JPEG")

    best_employee_id: int | None = None
    best_score = -1.0
    for employee_id, stored in profiles:
        score = float(np.dot(query_embedding, stored))
        if score > best_score:
            best_employee_id = employee_id
            best_score = score

    if best_employee_id is None or best_score < settings.face_recognition_threshold:
        raise FaceNotRecognizedError("Face was not recognized")
    return best_employee_id, min(1.0, max(0.0, best_score))


def recognize_face(
    metadata: FaceRecognitionMetadata,
    image_bytes: bytes,
    *,
    center_region: bool = False,
) -> dict[str, Any]:
    """Recognize one face and delegate all attendance rules to AttendanceService."""
    event_id = str(metadata.event_id)
    existing = _cached_event(event_id)
    if existing is not None:
        if existing["source"] != "face" or existing["device_id"] != metadata.device_id:
            raise FaceValidationError(
                "event_id is already associated with another attendance request"
            )
        return existing

    if center_region:
        query_embedding = extract_face_embedding(image_bytes, center_region=True)
    else:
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
    _cache_event(event_id, result)
    return result
