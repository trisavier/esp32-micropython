"""YuNet face detection and SFace/ArcFace recognition using the selected repository."""

from __future__ import annotations

import base64
import binascii
import logging
from collections import OrderedDict
from functools import lru_cache
from threading import Lock, RLock
from time import monotonic
from typing import Any, Callable, Sequence, TypeVar
from uuid import uuid4

import cv2
import numpy as np

from backend.attendance_service import (
    AttendanceAlreadyCompletedError,
    DuplicateAttendanceError,
    process_attendance,
)
from backend.config import Settings, get_settings
from backend.employee_service import EmployeeServiceError, get_employee
from backend.schemas import AttendanceEventInput, FaceRecognitionMetadata
from backend.storage import get_repository
from backend.sheets_repository import (
    RepositoryActions,
    SheetsRepositoryConnectionError,
    SheetsRepositoryProtocolError,
    SheetsRepositoryResponseError,
)


LOGGER = logging.getLogger("uvicorn.error")
EMBEDDING_DIMENSION = 128
EMBEDDING_BYTES = EMBEDDING_DIMENSION * np.dtype("<f4").itemsize
ARCFACE_DIMENSION = 512
ARCFACE_TEMPLATE = np.array(
    [[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366],
     [41.5493, 92.3655], [70.7299, 92.2041]], dtype=np.float32,
)
MIN_ENROLLMENT_IMAGES = 3
MAX_ENROLLMENT_IMAGES = 5
DETECTOR_MAX_SIDE = 640
ROTATION_CODES: dict[int, int] = {
    90: cv2.ROTATE_90_CLOCKWISE,
    180: cv2.ROTATE_180,
    270: cv2.ROTATE_90_COUNTERCLOCKWISE,
}
ResultT = TypeVar("ResultT")


class FaceServiceError(RuntimeError):
    """Base error translated to the versioned REST envelope."""

    code = "INTERNAL_ERROR"
    status_code = 500


class FaceAttendanceConflictError(FaceServiceError):
    """Face matched, but attendance rules disallow another event today."""

    status_code = 409

    def __init__(
        self, code: str, message: str, employee: dict[str, Any], confidence: float
    ) -> None:
        super().__init__(message)
        self.code = code
        self.employee = {
            "id": int(employee["id"]),
            "employee_code": str(employee["employee_code"]),
            "full_name": str(employee["full_name"]),
        }
        self.confidence = confidence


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
    """Thread-safe wrapper around mutable YuNet and recognizer objects."""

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
        kind = getattr(settings, "face_recognizer_kind", "sface")
        if not hasattr(cv2, "FaceDetectorYN") or (
            kind == "sface" and not hasattr(cv2, "FaceRecognizerSF")
        ):
            raise FaceModelUnavailableError(
                "Installed OpenCV lacks the configured face model API"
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
            self._kind = kind
            self._recognizer = (
                cv2.FaceRecognizerSF.create(str(settings.face_recognizer_model), "")
                if kind == "sface" else None
            )
            self._arcface_net = (
                cv2.dnn.readNetFromONNX(str(settings.face_recognizer_model))
                if kind == "arcface" else None
            )
        except cv2.error as exc:
            raise FaceModelUnavailableError(
                "OpenCV could not load the configured face models"
            ) from exc
        self._lock = Lock()
        self._warmed = False

    def warm_up(self) -> None:
        """Allocate the OpenCV inference buffers once, using synthetic input."""
        with self._lock:
            if self._warmed:
                return
            # Same center region as the ESP32 VGA frame after rotation.
            height, width = (448, 336) if get_settings().camera_device_rotation_deg in (90, 270) else (336, 448)
            self._detector.setInputSize((width, height))
            self._detector.detect(np.zeros((height, width, 3), dtype=np.uint8))
            if self._arcface_net is not None:
                self._arcface_net.setInput(np.zeros((1, 3, 112, 112), dtype=np.float32))
                self._arcface_net.forward()
            self._warmed = True

    def _detect_and_extract(self, image: np.ndarray) -> np.ndarray | None:
        """Run YuNet and the configured recognizer on one oriented image."""
        height, width = image.shape[:2]
        max_side = max(height, width)
        if max_side > DETECTOR_MAX_SIDE:
            scale = DETECTOR_MAX_SIDE / float(max_side)
            det_width = max(1, int(round(width * scale)))
            det_height = max(1, int(round(height * scale)))
            det_image = cv2.resize(
                image,
                (det_width, det_height),
                interpolation=cv2.INTER_AREA,
            )
        else:
            scale = 1.0
            det_width = width
            det_height = height
            det_image = image

        with self._lock:
            try:
                self._detector.setInputSize((det_width, det_height))
                detection_result = self._detector.detect(det_image)
                faces = (
                    detection_result[1]
                    if isinstance(detection_result, tuple)
                    else detection_result
                )
                face_count = 0 if faces is None else len(faces)
                if face_count == 0:
                    return None
                if face_count != 1:
                    raise MultipleFacesError(
                        f"Expected exactly one face, detected {face_count}"
                    )
                face = np.asarray(faces[0], dtype=np.float32).copy()
                if scale != 1.0:
                    face[:14] /= scale
                if getattr(self, "_kind", "sface") == "arcface":
                    landmarks = face[4:14].reshape(5, 2)
                    matrix, _ = cv2.estimateAffinePartial2D(
                        landmarks, ARCFACE_TEMPLATE, method=cv2.LMEDS
                    )
                    if matrix is None or not np.isfinite(matrix).all():
                        raise FaceModelDataError("Could not align face for ArcFace")
                    aligned = cv2.warpAffine(image, matrix, (112, 112))
                    blob = cv2.dnn.blobFromImage(
                        aligned, 1.0 / 127.5, (112, 112),
                        (127.5, 127.5, 127.5), swapRB=True,
                    )
                    self._arcface_net.setInput(blob)
                    feature = self._arcface_net.forward()
                else:
                    aligned = self._recognizer.alignCrop(image, face)
                    feature = self._recognizer.feature(aligned)
            except FaceServiceError:
                raise
            except cv2.error as exc:
                raise FaceModelDataError("Face inference failed") from exc
        dimension = (
            ARCFACE_DIMENSION
            if getattr(self, "_kind", "sface") == "arcface"
            else EMBEDDING_DIMENSION
        )
        return _normalize_embedding(feature, dimension=dimension)

    def extract_embedding(
        self,
        image_bytes: bytes,
        *,
        center_region: bool = False,
        rotation_deg: int = 0,
    ) -> np.ndarray:
        """Decode one supported image and return one normalized face embedding."""
        raw_image = _decode_image(image_bytes)
        if rotation_deg not in {0, 90, 180, 270}:
            raise FaceValidationError("rotation_deg must be one of: 0, 90, 180, 270")
        candidate_angles = [rotation_deg]
        if center_region:
            for fallback_angle in (0, 90, 270, 180):
                if fallback_angle not in candidate_angles:
                    candidate_angles.append(fallback_angle)

        for angle in candidate_angles:
            candidate = rotate_image(raw_image, angle)
            if center_region:
                candidate = _center_scan_region(candidate)
            embedding = self._detect_and_extract(candidate)
            if embedding is not None:
                return embedding

        raise NoFaceError("No face was detected in the JPEG")


def _repository() -> RepositoryActions:
    return get_repository()


def _call_repository(callback: Callable[[RepositoryActions], ResultT]) -> ResultT:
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
            "Face profile storage is currently unavailable"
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


def rotate_image(image: np.ndarray, rotation_deg: int) -> np.ndarray:
    """Rotate a decoded OpenCV image clockwise by 0, 90, 180, or 270 degrees."""
    if rotation_deg == 0:
        return image
    rotation_code = ROTATION_CODES.get(rotation_deg)
    if rotation_code is None:
        raise FaceValidationError("rotation_deg must be one of: 0, 90, 180, 270")
    return np.ascontiguousarray(cv2.rotate(image, rotation_code))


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


def _normalize_embedding(feature: Any, *, dimension: int = EMBEDDING_DIMENSION) -> np.ndarray:
    embedding = np.asarray(feature, dtype=np.float32).reshape(-1).copy()
    if embedding.size != dimension:
        raise FaceModelDataError(
            f"Expected {dimension} embedding values, got {embedding.size}"
        )
    if not np.isfinite(embedding).all():
        raise FaceModelDataError("Embedding contains non-finite values")
    norm = float(np.linalg.norm(embedding))
    if norm <= 0:
        raise FaceModelDataError("Embedding has zero norm")
    return np.asarray(embedding / norm, dtype=np.float32)


def serialize_embedding_base64(feature: Any) -> str:
    """Encode a normalized SFace or ArcFace vector as Base64 float32."""
    embedding = np.asarray(feature, dtype=np.float32).reshape(-1).copy()
    if embedding.size not in (EMBEDDING_DIMENSION, ARCFACE_DIMENSION):
        raise FaceModelDataError("Face embedding has an invalid dimension")
    if not np.isfinite(embedding).all():
        raise FaceModelDataError("Embedding contains non-finite values")
    norm = float(np.linalg.norm(embedding))
    if norm <= 0:
        raise FaceModelDataError("Embedding has zero norm")
    if not np.isclose(norm, 1.0, rtol=1e-5, atol=1e-6):
        embedding = np.asarray(embedding / norm, dtype=np.float32)
    raw = np.asarray(embedding, dtype="<f4").tobytes(order="C")
    return base64.b64encode(raw).decode("ascii")


def deserialize_embedding_base64(value: Any) -> np.ndarray:
    """Strictly decode and validate one stored SFace or ArcFace vector."""
    if not isinstance(value, str) or not value:
        raise FaceModelDataError("Stored face embedding is not Base64 text")
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise FaceModelDataError("Stored face embedding is invalid Base64") from exc
    if len(raw) not in (EMBEDDING_BYTES, ARCFACE_DIMENSION * 4):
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
    image_bytes: bytes,
    *,
    center_region: bool = False,
    rotation_deg: int = 0,
) -> np.ndarray:
    """Extraction seam kept small so service tests can avoid real photos."""
    return get_face_engine().extract_embedding(
        image_bytes,
        center_region=center_region,
        rotation_deg=rotation_deg,
    )


_PROFILE_CACHE_LOCK = RLock()
_PROFILE_LOAD_LOCK = Lock()
_PROFILE_GENERATION = 0
_PROFILE_CACHE_MODEL: str | None = None
_PROFILE_CACHE_EXPIRES_AT = 0.0
_PROFILE_CACHE: tuple[tuple[int, np.ndarray], ...] = ()
_EVENT_CACHE_LOCK = RLock()
_EVENT_GENERATION = 0
_EVENT_CACHE_MAX_ITEMS = 128
_EVENT_CACHE: OrderedDict[str, dict[str, Any]] = OrderedDict()
_DISPLAY_NAMES: OrderedDict[int, tuple[float, dict[str, Any]]] = OrderedDict()


def clear_face_profile_cache() -> None:
    """Invalidate the process-local active profile cache."""
    global _PROFILE_CACHE_MODEL, _PROFILE_CACHE_EXPIRES_AT, _PROFILE_CACHE
    global _PROFILE_GENERATION
    with _PROFILE_CACHE_LOCK:
        _PROFILE_GENERATION += 1
        _PROFILE_CACHE_MODEL = None
        _PROFILE_CACHE_EXPIRES_AT = 0.0
        _PROFILE_CACHE = ()


def clear_face_event_cache() -> None:
    """Clear process-local replay results; storage remains authoritative."""
    global _EVENT_GENERATION
    with _EVENT_CACHE_LOCK:
        _EVENT_GENERATION += 1
        _EVENT_CACHE.clear()
        _DISPLAY_NAMES.clear()


def discard_face_events(event_ids: list[str]) -> None:
    """A scan finishing concurrently must not cache a deleted record again."""
    global _EVENT_GENERATION
    with _EVENT_CACHE_LOCK:
        _EVENT_GENERATION += 1
        for event_id in event_ids:
            _EVENT_CACHE.pop(event_id, None)


def remember_display_name(employee: dict[str, Any]) -> None:
    """Short-lived name only, never an authorization or attendance decision."""
    identity = {k: employee[k] for k in ("id", "full_name", "employee_code")}
    employee_id = int(identity["id"])
    with _EVENT_CACHE_LOCK:
        if employee.get("active", True):
            _DISPLAY_NAMES[employee_id] = (monotonic() + 120, identity)
            _DISPLAY_NAMES.move_to_end(employee_id)
            while len(_DISPLAY_NAMES) > _EVENT_CACHE_MAX_ITEMS:
                _DISPLAY_NAMES.popitem(last=False)
        else:
            _DISPLAY_NAMES.pop(employee_id, None)


def _conflict_employee(employee_id: int) -> dict[str, Any] | None:
    with _EVENT_CACHE_LOCK:
        item = _DISPLAY_NAMES.get(employee_id)
        if item is not None and item[0] > monotonic():
            return dict(item[1])
    try:
        employee = get_employee(employee_id)
    except EmployeeServiceError:
        # An optional display name must not mask the confirmed attendance decision.
        return None
    remember_display_name(employee)
    return employee


def _cached_event(event_id: str) -> dict[str, Any] | None:
    with _EVENT_CACHE_LOCK:
        result = _EVENT_CACHE.get(event_id)
        if result is None:
            return None
        _EVENT_CACHE.move_to_end(event_id)
        return dict(result)


def _cache_event(event_id: str, result: dict[str, Any], generation: int) -> None:
    with _EVENT_CACHE_LOCK:
        if generation != _EVENT_GENERATION:
            return
        _EVENT_CACHE[event_id] = dict(result)
        _EVENT_CACHE.move_to_end(event_id)
        while len(_EVENT_CACHE) > _EVENT_CACHE_MAX_ITEMS:
            _EVENT_CACHE.popitem(last=False)


def _load_profiles(settings: Settings) -> tuple[tuple[int, np.ndarray], ...]:
    """Fetch and validate a complete snapshot before publishing it."""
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
            embedding = deserialize_embedding_base64(item["embedding_base64"])
            expected = (
                ARCFACE_DIMENSION
                if getattr(settings, "face_recognizer_kind", "sface") == "arcface"
                else EMBEDDING_DIMENSION
            )
            if embedding.size != expected:
                raise ValueError("face profile dimension does not match model")
            loaded.append((employee_id, embedding))
    except (KeyError, TypeError, ValueError) as exc:
        raise FaceModelDataError(
            "Storage returned invalid active face profiles"
        ) from exc
    return tuple(loaded)


def _active_profiles(*, force_refresh: bool = False) -> tuple[tuple[int, np.ndarray], ...]:
    """Keep valid profiles readable while the background task waits for Sheets."""
    global _PROFILE_CACHE_MODEL, _PROFILE_CACHE_EXPIRES_AT, _PROFILE_CACHE
    settings = get_settings()

    def current() -> tuple[tuple[int, np.ndarray], ...] | None:
        with _PROFILE_CACHE_LOCK:
            if _PROFILE_CACHE_MODEL == settings.face_model_name and monotonic() < _PROFILE_CACHE_EXPIRES_AT:
                return _PROFILE_CACHE
        return None

    if not force_refresh:
        cached = current()
        if cached is not None:
            return cached
    with _PROFILE_LOAD_LOCK:
        while True:
            if not force_refresh:
                cached = current()
                if cached is not None:
                    return cached
            with _PROFILE_CACHE_LOCK:
                generation = _PROFILE_GENERATION
            loaded = _load_profiles(settings)
            with _PROFILE_CACHE_LOCK:
                if generation != _PROFILE_GENERATION:
                    # Enrollment/deletion finished during I/O. Discard this snapshot.
                    continue
                _PROFILE_CACHE = loaded
                _PROFILE_CACHE_MODEL = settings.face_model_name
                _PROFILE_CACHE_EXPIRES_AT = monotonic() + settings.face_cache_ttl_seconds
                return loaded


def warm_face_runtime(*, refresh_profiles: bool = False) -> dict[str, int]:
    """Load ONNX models and active profiles while the operator aligns a face."""
    get_face_engine().warm_up()
    if refresh_profiles:
        profiles = _active_profiles(force_refresh=True)
    else:
        profiles = _active_profiles()
    return {"active_profiles": len(profiles)}


def _require_employee_active(employee_id: int) -> None:
    employee = _call_repository(lambda repository: repository.get_employee(employee_id))
    if not bool(employee.get("active")):
        raise FaceEmployeeInactiveError(f"Employee {employee_id} is inactive")


def _write_profiles(callback: Callable[[RepositoryActions], ResultT]) -> ResultT:
    """Sheets may commit a change even when its HTTP response is lost."""
    try:
        return _call_repository(callback)
    finally:
        clear_face_profile_cache()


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
    result = _write_profiles(
        lambda repository: repository.replace_face_profiles(
            employee_id=employee_id,
            enrollment_id=enrollment_id,
            model_name=settings.face_model_name,
            profiles=profiles,
            request_id=str(uuid4()),
        )
    )
    try:
        return {
            "employee_id": int(result["employee_id"]),
            "model_name": str(result["model_name"]),
            "accepted_images": int(result["accepted_images"]),
            "profile_active": bool(result["profile_active"]),
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise FaceServiceError(
            "Storage returned an invalid face enrollment result"
        ) from exc


def delete_face_profiles(employee_id: int) -> dict[str, int]:
    """Idempotently clear the active pointer without deleting audit rows."""
    result = _write_profiles(
        lambda repository: repository.delete_face_profiles(
            employee_id, request_id=str(uuid4())
        )
    )
    try:
        return {
            "employee_id": int(result["employee_id"]),
            "deleted_profiles": int(result["deleted_profiles"]),
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise FaceServiceError(
            "Storage returned an invalid face deletion result"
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
    rotation_deg: int | None = None,
) -> dict[str, Any]:
    """Recognize one face and delegate all attendance rules to AttendanceService."""
    event_id = str(metadata.event_id)
    generation = _EVENT_GENERATION
    existing = _cached_event(event_id)
    if existing is not None:
        if existing["source"] != "face" or existing["device_id"] != metadata.device_id:
            raise FaceValidationError(
                "event_id is already associated with another attendance request"
            )
        return existing

    if rotation_deg is None:
        device_rotation_deg = (
            get_settings().camera_device_rotation_deg if center_region else 0
        )
    else:
        device_rotation_deg = rotation_deg

    started = monotonic()
    if device_rotation_deg:
        query_embedding = extract_face_embedding(
            image_bytes,
            center_region=center_region,
            rotation_deg=device_rotation_deg,
        )
    elif center_region:
        query_embedding = extract_face_embedding(image_bytes, center_region=True)
    else:
        query_embedding = extract_face_embedding(image_bytes)
    extracted = monotonic()
    employee_id, confidence = _match_employee(query_embedding)
    matched = monotonic()
    try:
        result = process_attendance(
            AttendanceEventInput(
                event_id=metadata.event_id,
                employee_id=employee_id,
                device_id=metadata.device_id,
                source="face",
                confidence=confidence,
            )
        )
    except (AttendanceAlreadyCompletedError, DuplicateAttendanceError) as exc:
        employee = _conflict_employee(employee_id)
        if employee is None:
            raise
        raise FaceAttendanceConflictError(
            exc.code, str(exc), employee, confidence
        ) from exc
    finally:
        LOGGER.info(
            "Face timings inference_ms=%.0f match_ms=%.0f attendance_ms=%.0f",
            (extracted - started) * 1000, (matched - extracted) * 1000,
            (monotonic() - matched) * 1000,
        )
    if result["source"] != "face" or result["device_id"] != metadata.device_id:
        raise FaceValidationError(
            "event_id is already associated with another attendance request"
        )
    remember_display_name(result["employee"])
    _cache_event(event_id, result, generation)
    return result
