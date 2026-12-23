"""FastAPI app with configurable storage, face recognition and operator pages."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import date
import asyncio
import logging
from pathlib import Path as FileSystemPath
from typing import Annotated, Any
from uuid import UUID

from fastapi import (
    BackgroundTasks,
    FastAPI,
    File,
    Form,
    Header,
    Path,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import WithJsonSchema

from backend.camera_preview_service import (
    CameraDeviceError,
    CameraDeviceResponse,
    fetch_camera_snapshot,
    request_camera_device,
)
from backend.access_service import (
    AccessServiceError,
    AccessValidationError,
    list_access_events,
)
from backend.attendance_service import (
    AttendanceServiceError,
    AttendanceValidationError,
    list_attendance,
)
from backend.attendance_admin import admin_setup, admin_status, remove_employee, reset_employee_today
from backend.sqlite_reset import ResetError
from backend.config import get_settings
from backend.employee_service import (
    EmployeeServiceError,
    create_employee,
    get_employee,
    list_employees,
    update_employee,
)
from backend.face_service import (
    MAX_ENROLLMENT_IMAGES,
    MIN_ENROLLMENT_IMAGES,
    FaceAttendanceConflictError,
    FaceServiceError,
    FaceValidationError,
    clear_face_profile_cache,
    delete_face_profiles,
    enroll_face,
    recognize_face,
    remember_display_name,
    warm_face_runtime,
)
from backend.fingerprint_service import (
    FingerprintServiceError,
    bind_fingerprint_credential,
    require_unbound_fingerprint_slot,
)
from backend.mqtt_service import get_mqtt_service
from backend.storage import get_repository
from backend.sqlite_admin import daily_backup
from backend.schemas import (
    AccessHistoryFilters,
    AccessList,
    AccessResult,
    ApiResponse,
    AttendanceHistoryFilters,
    AttendanceList,
    AttendanceResult,
    AttendanceSource,
    Employee,
    EmployeeCreate,
    EmployeeList,
    EmployeeUpdate,
    FaceDeleteResult,
    FaceEnrollmentResult,
    FaceRecognitionMetadata,
    FingerprintCredential,
    FingerprintCredentialBind,
    FingerprintEnrollCommandInput,
    HealthData,
)


LOGGER = logging.getLogger(__name__)
STATIC_DIR = FileSystemPath(__file__).resolve().parent / "static"
FACE_TEST_PAGE = STATIC_DIR / "face_test.html"
CAMERA_PREVIEW_PAGE = STATIC_DIR / "camera_preview.html"
ATTENDANCE_REPORT_PAGE = STATIC_DIR / "attendance_report.html"
FACE_ENROLLMENT_PAGE = STATIC_DIR / "face_enrollment.html"
OPERATOR_PAGE_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "frame-ancestors 'self'",
    "X-Content-Type-Options": "nosniff",
}

BinaryUpload = Annotated[
    UploadFile,
    WithJsonSchema({"type": "string", "format": "binary"}),
]

async def _sqlite_backup_loop():
    while True:
        try:
            if await asyncio.to_thread(daily_backup, get_settings().sqlite_path):
                LOGGER.info("SQLite daily backup verified")
        except Exception:
            LOGGER.exception("SQLite backup failed. Check free space and database integrity.")
        await asyncio.sleep(3600)


@asynccontextmanager
async def app_lifespan(_app: FastAPI):
    # Fail startup before accepting scans if a configured database is missing.
    get_repository()
    LOGGER.info("Storage ready: %s", get_settings().storage_backend)
    mqtt_service = get_mqtt_service()
    mqtt_service.start()
    tasks = [asyncio.create_task(_refresh_face_runtime_loop())]
    if get_settings().storage_backend == "sqlite":
        tasks.append(asyncio.create_task(_sqlite_backup_loop()))
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        mqtt_service.stop()


app = FastAPI(
    title="Smart Attendance API",
    version="0.10.0",
    description="Face attendance and fingerprint access with ESP32 and local SQLite storage",
    lifespan=app_lifespan,
)


def _success(data: Any) -> dict[str, Any]:
    return {"success": True, "data": data, "error": None}


def _error(code: str, message: str, status_code: int) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={
            "success": False,
            "data": None,
            "error": {"code": code, "message": message},
        },
    )


@app.exception_handler(RequestValidationError)
async def validation_error_handler(
    _request: Request, exception: RequestValidationError
) -> JSONResponse:
    first_error = exception.errors()[0] if exception.errors() else None
    message = (
        first_error.get("msg", "Request validation failed")
        if first_error
        else "Request validation failed"
    )
    return _error("VALIDATION_ERROR", message, status.HTTP_422_UNPROCESSABLE_CONTENT)


@app.exception_handler(EmployeeServiceError)
async def employee_error_handler(
    _request: Request, exception: EmployeeServiceError
) -> JSONResponse:
    return _error(exception.code, str(exception), exception.status_code)


@app.exception_handler(ResetError)
async def reset_error_handler(_request: Request, exception: ResetError) -> JSONResponse:
    response = _error(exception.code, str(exception), exception.status_code)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(AttendanceServiceError)
async def attendance_error_handler(
    _request: Request, exception: AttendanceServiceError
) -> JSONResponse:
    return _error(exception.code, str(exception), exception.status_code)


@app.exception_handler(AccessServiceError)
async def access_error_handler(
    _request: Request, exception: AccessServiceError
) -> JSONResponse:
    return _error(exception.code, str(exception), exception.status_code)


@app.exception_handler(FaceServiceError)
async def face_error_handler(
    _request: Request, exception: FaceServiceError
) -> JSONResponse:
    if isinstance(exception, FaceAttendanceConflictError):
        return JSONResponse(
            status_code=exception.status_code,
            content={
                "success": False,
                "data": None,
                "error": {
                    "code": exception.code,
                    "message": str(exception),
                    "employee": exception.employee,
                    "confidence": exception.confidence,
                },
            },
        )
    return _error(exception.code, str(exception), exception.status_code)


@app.exception_handler(FingerprintServiceError)
async def fingerprint_error_handler(
    _request: Request, exception: FingerprintServiceError
) -> JSONResponse:
    return _error(exception.code, str(exception), exception.status_code)


@app.exception_handler(CameraDeviceError)
async def camera_device_error_handler(
    _request: Request, exception: CameraDeviceError
) -> JSONResponse:
    return _error(exception.code, str(exception), exception.status_code)


@app.get("/health", include_in_schema=False)
def legacy_health() -> dict[str, str]:
    """Preserve the Stage 2 health path for existing local instructions."""
    return {"status": "ok"}


@app.get("/api/v1/health", response_model=ApiResponse[HealthData])
def health() -> dict[str, Any]:
    """Report FastAPI process health."""
    return _success({"status": "ok", "service": "smart-attendance-api"})


@app.get("/api/v1/storage/health")
def storage_health() -> Any:
    """Check the configured backend without exposing database paths or employee data."""
    try:
        get_repository().health()
    except (RuntimeError, OSError, ValueError):
        return _error("STORAGE_UNAVAILABLE", "Storage check failed", 503)
    return _success({"status": "ok", "storage_backend": get_settings().storage_backend})


@app.get("/api/v1/devices/{device_id}/mqtt-status")
def mqtt_device_status(
    device_id: str = Path(min_length=3, max_length=64),
) -> Any:
    """Return the latest heartbeat, treating silence over 45 seconds as offline."""
    device_status = get_mqtt_service().device_status(device_id)
    if device_status is None:
        return _error(
            "DEVICE_STATUS_UNKNOWN",
            "No MQTT heartbeat has been received for this device",
            status.HTTP_404_NOT_FOUND,
        )
    return _success(device_status)


def _publish_device_command(
    device_id: str,
    command_name: str,
    payload: dict[str, Any] | None = None,
) -> Any:
    mqtt_service = get_mqtt_service()
    device_status = mqtt_service.device_status(device_id)
    if device_status is None or device_status["status"] != "ONLINE":
        return _error(
            "DEVICE_OFFLINE",
            "The device has no current ONLINE heartbeat",
            status.HTTP_409_CONFLICT,
        )
    if command_name == "enroll-fingerprint":
        if payload is None or "finger_id" not in payload:
            return _error("VALIDATION_ERROR", "Missing finger_id", 422)
        require_unbound_fingerprint_slot(device_id, payload["finger_id"])
    try:
        return _success(
            mqtt_service.publish_command(device_id, command_name, payload)
        )
    except RuntimeError as exc:
        return _error("MQTT_UNAVAILABLE", str(exc), status.HTTP_503_SERVICE_UNAVAILABLE)


@app.post(
    "/api/v1/devices/{device_id}/commands/capture-face",
    status_code=status.HTTP_202_ACCEPTED,
)
def command_capture_face(
    device_id: str = Path(min_length=3, max_length=64),
) -> Any:
    """Ask one online ESP32 to perform a single face attendance scan."""
    return _publish_device_command(device_id, "capture-face")


@app.post(
    "/api/v1/devices/{device_id}/commands/enroll-fingerprint",
    status_code=status.HTTP_202_ACCEPTED,
)
def command_enroll_fingerprint(
    command: FingerprintEnrollCommandInput,
    device_id: str = Path(min_length=3, max_length=64),
) -> Any:
    """Ask one online ESP32 to enroll two scans into an AS608 slot."""
    return _publish_device_command(
        device_id,
        "enroll-fingerprint",
        {"finger_id": command.finger_id},
    )


@app.get("/api/v1/devices/{device_id}/commands/{command_id}")
def mqtt_command_status(
    device_id: str = Path(min_length=3, max_length=64),
    command_id: UUID = Path(),
) -> Any:
    """Return the latest ACCEPTED/COMPLETED/FAILED state for a command."""
    command = get_mqtt_service().command_status(device_id, str(command_id))
    if command is None:
        return _error(
            "COMMAND_NOT_FOUND",
            "No MQTT command with this ID exists for the device",
            status.HTTP_404_NOT_FOUND,
        )
    return _success(command)


@app.get("/face-test", include_in_schema=False, response_class=FileResponse)
def face_test_page() -> FileResponse:
    """Serve a local-only operator page for Stage 6 face testing."""
    return FileResponse(FACE_TEST_PAGE, media_type="text/html")


@app.get("/camera-preview", include_in_schema=False, response_class=FileResponse)
def camera_preview_page() -> FileResponse:
    """Serve the LAN-only ESP32 snapshot and attendance control page."""
    return FileResponse(CAMERA_PREVIEW_PAGE, media_type="text/html")


@app.get("/", include_in_schema=False, response_class=FileResponse)
@app.get("/attendance-report", include_in_schema=False, response_class=FileResponse)
def attendance_report_page() -> FileResponse:
    """Serve the dashboard and the daily attendance report on the API origin."""
    return FileResponse(ATTENDANCE_REPORT_PAGE, media_type="text/html", headers=OPERATOR_PAGE_HEADERS)


@app.get("/face-enrollment", include_in_schema=False, response_class=FileResponse)
def face_enrollment_page() -> FileResponse:
    """Register employees, face profiles and fingerprint slots."""
    return FileResponse(FACE_ENROLLMENT_PAGE, media_type="text/html", headers=OPERATOR_PAGE_HEADERS)


@app.get("/static/vue.global.prod.js", include_in_schema=False, response_class=FileResponse)
def enrollment_runtime() -> FileResponse:
    return FileResponse(STATIC_DIR / "vue.global.prod.js", media_type="text/javascript",
                        headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"})


def _camera_device_response(response: CameraDeviceResponse) -> Response:
    return Response(
        content=response.body,
        status_code=response.status_code,
        media_type=response.content_type,
        headers={"Cache-Control": "no-store, max-age=0"},
    )


def _warm_face_runtime_safely(*, refresh_profiles: bool = False) -> None:
    try:
        result = warm_face_runtime(refresh_profiles=refresh_profiles)
        logging.getLogger("uvicorn.error").info(
            "Face runtime ready with %s active profiles", result["active_profiles"]
        )
    except Exception as exception:
        LOGGER.warning("Face runtime warm-up failed: %s", exception)


async def _refresh_face_runtime_loop() -> None:
    """Keep profiles warm before their TTL expires, including GPIO scans."""
    while True:
        await asyncio.to_thread(_warm_face_runtime_safely, refresh_profiles=True)
        ttl = get_settings().face_cache_ttl_seconds
        await asyncio.sleep(max(1, ttl // 2))


@app.get("/api/v1/camera/device-health", response_class=Response)
def camera_device_health(
    device_host: str = Query(min_length=7, max_length=15),
) -> Response:
    """Proxy ESP32 health while allowing only a private IPv4 destination."""
    return _camera_device_response(request_camera_device(device_host, "/health"))


@app.get("/api/v1/camera/snapshot", response_class=Response)
def camera_snapshot(
    device_host: str = Query(min_length=7, max_length=15),
) -> Response:
    """Proxy one JPEG through RAM without writing it to disk or persistence."""
    return _camera_device_response(fetch_camera_snapshot(device_host))


@app.post("/api/v1/camera/preview-start", response_class=Response)
def camera_preview_start(
    background_tasks: BackgroundTasks,
    device_host: str = Query(min_length=7, max_length=15),
) -> Response:
    """Start a bounded low-latency VGA alignment session."""
    response = _camera_device_response(
        request_camera_device(device_host, "/preview/start", method="POST")
    )
    background_tasks.add_task(_warm_face_runtime_safely)
    return response


@app.post("/api/v1/camera/preview-stop", response_class=Response)
def camera_preview_stop(
    device_host: str = Query(min_length=7, max_length=15),
) -> Response:
    """Stop alignment and return the ESP32 camera/Wi-Fi to the cool idle state."""
    return _camera_device_response(
        request_camera_device(device_host, "/preview/stop", method="POST")
    )


@app.post("/api/v1/camera/recognize", response_class=Response)
def camera_recognize(
    device_host: str = Query(min_length=7, max_length=15),
) -> Response:
    """Ask the ESP32 to capture once and send that frame to Face AI."""
    return _camera_device_response(
        request_camera_device(device_host, "/recognize", method="POST")
    )


@app.get("/api/v1/employees", response_model=ApiResponse[EmployeeList])
def employees_list(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    active: bool | None = Query(default=None),
    search: str | None = Query(default=None, max_length=150),
) -> dict[str, Any]:
    """List employees through the persistence service."""
    return _success(
        list_employees(
            page=page,
            page_size=page_size,
            active=active,
            search=search,
        )
    )


@app.post(
    "/api/v1/employees",
    response_model=ApiResponse[Employee],
    status_code=status.HTTP_201_CREATED,
)
def employees_create(payload: EmployeeCreate) -> dict[str, Any]:
    """Create one employee through the persistence service."""
    return _success(create_employee(payload))


@app.get("/api/v1/employees/{employee_id}", response_model=ApiResponse[Employee])
def employees_get(
    employee_id: int = Path(gt=0),
) -> dict[str, Any]:
    """Return one employee through the persistence service."""
    return _success(get_employee(employee_id))


app.add_api_route("/api/v1/employees/{employee_id}", remove_employee, methods=["DELETE"])


@app.patch("/api/v1/employees/{employee_id}", response_model=ApiResponse[Employee])
def employees_update(
    payload: EmployeeUpdate,
    employee_id: int = Path(gt=0),
) -> dict[str, Any]:
    """Update mutable employee fields through the persistence service."""
    try:
        employee = update_employee(employee_id, payload)
    finally:
        # A timed-out request may already have changed the active profile list.
        if payload.active is not None:
            clear_face_profile_cache()
    remember_display_name(employee)
    return _success(employee)


@app.post(
    "/api/v1/fingerprints/credentials",
    response_model=ApiResponse[FingerprintCredential],
    status_code=status.HTTP_201_CREATED,
)
def fingerprints_bind(payload: FingerprintCredentialBind) -> dict[str, Any]:
    """Bind an AS608 template slot after local two-scan enrollment."""
    return _success(bind_fingerprint_credential(payload))


def _read_upload(upload: UploadFile) -> bytes:
    """Read at most one byte beyond the configured limit for safe rejection."""
    return upload.file.read(get_settings().face_max_upload_bytes + 1)


@app.post(
    "/api/v1/faces/enroll",
    response_model=ApiResponse[FaceEnrollmentResult],
    status_code=status.HTTP_201_CREATED,
)
def faces_enroll(
    employee_id: Annotated[int, Form(gt=0)],
    files: Annotated[list[BinaryUpload], File()],
) -> dict[str, Any]:
    """Create three to five profiles with the configured face recognizer."""
    if not MIN_ENROLLMENT_IMAGES <= len(files) <= MAX_ENROLLMENT_IMAGES:
        raise FaceValidationError("Enrollment requires between 3 and 5 image files")
    return _success(enroll_face(employee_id, [_read_upload(file) for file in files]))


@app.post(
    "/api/v1/faces/recognize",
    response_model=ApiResponse[AttendanceResult],
)
def faces_recognize(
    device_id: Annotated[str, Form(min_length=1, max_length=64)],
    event_id: Annotated[UUID, Form()],
    correlation_id: Annotated[UUID, Form()],
    file: Annotated[BinaryUpload, File()],
    scan_region: Annotated[str | None, Header(alias="X-Face-Scan-Region")] = None,
) -> dict[str, Any]:
    """Recognize one supported image and delegate the result to AttendanceService."""
    if scan_region not in (None, "center"):
        raise FaceValidationError("X-Face-Scan-Region must be center")
    metadata = FaceRecognitionMetadata(
        device_id=device_id,
        event_id=event_id,
        correlation_id=correlation_id,
    )
    return _success(
        recognize_face(
            metadata,
            _read_upload(file),
            center_region=scan_region == "center",
        )
    )


@app.delete(
    "/api/v1/faces/{employee_id}",
    response_model=ApiResponse[FaceDeleteResult],
)
def faces_delete(employee_id: int = Path(gt=0)) -> dict[str, Any]:
    """Idempotently deactivate an employee's face profiles."""
    return _success(delete_face_profiles(employee_id))


app.add_api_route("/api/v1/attendance/admin-status", admin_status, methods=["GET"])
app.add_api_route("/api/v1/attendance/admin-setup", admin_setup, methods=["POST"])
app.add_api_route("/api/v1/attendance/reset-today", reset_employee_today, methods=["POST"])


@app.get("/api/v1/attendance", response_model=ApiResponse[AttendanceList])
def attendance_list(
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    employee_id: int | None = Query(default=None, gt=0),
    device_id: str | None = Query(default=None, max_length=64),
    source: AttendanceSource | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> dict[str, Any]:
    """Return attendance history through ``AttendanceService``."""
    if date_from is not None and date_to is not None and date_from > date_to:
        raise AttendanceValidationError("date_from must be on or before date_to")
    filters = AttendanceHistoryFilters(
        date_from=date_from,
        date_to=date_to,
        employee_id=employee_id,
        device_id=device_id,
        source=source,
        page=page,
        page_size=page_size,
    )
    return _success(list_attendance(filters))


@app.get("/api/v1/access-events", response_model=ApiResponse[AccessList])
def access_event_list(
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    employee_id: int | None = Query(default=None, gt=0),
    device_id: str | None = Query(default=None, max_length=64),
    access_result: AccessResult | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> dict[str, Any]:
    """Return fingerprint access decisions for the operator dashboard."""
    if date_from is not None and date_to is not None and date_from > date_to:
        raise AccessValidationError("date_from must be on or before date_to")
    filters = AccessHistoryFilters(
        date_from=date_from,
        date_to=date_to,
        employee_id=employee_id,
        device_id=device_id,
        access_result=access_result,
        page=page,
        page_size=page_size,
    )
    return _success(list_access_events(filters))
