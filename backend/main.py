"""FastAPI application through the Stage 6 Face AI service."""

from __future__ import annotations

from datetime import date
import logging
from pathlib import Path as FileSystemPath
from typing import Annotated, Any
from uuid import UUID

from fastapi import FastAPI, File, Form, Path, Query, Request, UploadFile, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from mysql.connector import Error as MySQLError
from pydantic import WithJsonSchema

from backend.database import DatabaseConfigurationError, DatabaseUnavailableError
from backend.attendance_service import (
    AttendanceServiceError,
    AttendanceValidationError,
    list_attendance,
)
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
    FaceServiceError,
    FaceValidationError,
    delete_face_profiles,
    enroll_face,
    recognize_face,
)
from backend.schemas import (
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
    HealthData,
)


LOGGER = logging.getLogger(__name__)
FACE_TEST_PAGE = FileSystemPath(__file__).resolve().parent / "static" / "face_test.html"

BinaryUpload = Annotated[
    UploadFile,
    WithJsonSchema({"type": "string", "format": "binary"}),
]

app = FastAPI(
    title="Smart Attendance API",
    version="0.6.0",
    description="Stage 6 Face AI and transactional attendance service",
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


@app.exception_handler(AttendanceServiceError)
async def attendance_error_handler(
    _request: Request, exception: AttendanceServiceError
) -> JSONResponse:
    return _error(exception.code, str(exception), exception.status_code)


@app.exception_handler(FaceServiceError)
async def face_error_handler(
    _request: Request, exception: FaceServiceError
) -> JSONResponse:
    return _error(exception.code, str(exception), exception.status_code)


@app.exception_handler(DatabaseConfigurationError)
@app.exception_handler(DatabaseUnavailableError)
async def database_error_handler(
    _request: Request, exception: RuntimeError
) -> JSONResponse:
    LOGGER.warning("Database unavailable: %s", exception)
    return _error(
        "DATABASE_UNAVAILABLE",
        "Database is not configured or is currently unavailable",
        status.HTTP_503_SERVICE_UNAVAILABLE,
    )


@app.exception_handler(MySQLError)
async def mysql_error_handler(_request: Request, exception: MySQLError) -> JSONResponse:
    LOGGER.exception("Unhandled MySQL error", exc_info=exception)
    return _error(
        "INTERNAL_ERROR",
        "An internal database error occurred",
        status.HTTP_500_INTERNAL_SERVER_ERROR,
    )


@app.get("/health", include_in_schema=False)
def legacy_health() -> dict[str, str]:
    """Preserve the Stage 2 health path for existing local instructions."""
    return {"status": "ok"}


@app.get("/api/v1/health", response_model=ApiResponse[HealthData])
def health() -> dict[str, Any]:
    """Report process health without requiring MySQL to be online."""
    return _success({"status": "ok", "service": "smart-attendance-api"})


@app.get("/face-test", include_in_schema=False, response_class=FileResponse)
def face_test_page() -> FileResponse:
    """Serve a local-only operator page for Stage 6 face testing."""
    return FileResponse(FACE_TEST_PAGE, media_type="text/html")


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


@app.patch("/api/v1/employees/{employee_id}", response_model=ApiResponse[Employee])
def employees_update(
    payload: EmployeeUpdate,
    employee_id: int = Path(gt=0),
) -> dict[str, Any]:
    """Update mutable employee fields through the persistence service."""
    return _success(update_employee(employee_id, payload))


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
    """Create three to five SFace profiles for one active employee."""
    if not MIN_ENROLLMENT_IMAGES <= len(files) <= MAX_ENROLLMENT_IMAGES:
        raise FaceValidationError("Enrollment requires between 3 and 5 JPEG files")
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
) -> dict[str, Any]:
    """Recognize one JPEG and delegate the result to AttendanceService."""
    metadata = FaceRecognitionMetadata(
        device_id=device_id,
        event_id=event_id,
        correlation_id=correlation_id,
    )
    return _success(recognize_face(metadata, _read_upload(file)))


@app.delete(
    "/api/v1/faces/{employee_id}",
    response_model=ApiResponse[FaceDeleteResult],
)
def faces_delete(employee_id: int = Path(gt=0)) -> dict[str, Any]:
    """Idempotently deactivate an employee's face profiles."""
    return _success(delete_face_profiles(employee_id))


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
