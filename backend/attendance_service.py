"""Attendance rules delegated to the atomic Apps Script persistence action."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Callable, TypeVar

from backend.schemas import AttendanceEventInput, AttendanceHistoryFilters
from backend.sheets_repository import (
    SheetsRepository,
    SheetsRepositoryConnectionError,
    SheetsRepositoryProtocolError,
    SheetsRepositoryResponseError,
)


VIETNAM_TIMEZONE = timezone(timedelta(hours=7), name="Asia/Ho_Chi_Minh")
ResultT = TypeVar("ResultT")


class AttendanceServiceError(RuntimeError):
    """Base service error translated to the REST error envelope."""

    code = "INTERNAL_ERROR"
    status_code = 500


class AttendanceValidationError(AttendanceServiceError):
    code = "VALIDATION_ERROR"
    status_code = 422


class AttendanceEmployeeNotFoundError(AttendanceServiceError):
    code = "EMPLOYEE_NOT_FOUND"
    status_code = 404


class AttendanceEmployeeInactiveError(AttendanceServiceError):
    code = "EMPLOYEE_INACTIVE"
    status_code = 409


class AttendanceDeviceNotFoundError(AttendanceServiceError):
    code = "DEVICE_NOT_FOUND"
    status_code = 404


class AttendanceDeviceInactiveError(AttendanceServiceError):
    code = "DEVICE_INACTIVE"
    status_code = 409


class DuplicateAttendanceError(AttendanceServiceError):
    code = "DUPLICATE_ATTENDANCE"
    status_code = 409


class AttendanceAlreadyCompletedError(AttendanceServiceError):
    code = "ATTENDANCE_ALREADY_COMPLETED"
    status_code = 409


class AttendanceStorageUnavailableError(AttendanceServiceError):
    code = "STORAGE_UNAVAILABLE"
    status_code = 503


ERROR_TYPES: dict[str, type[AttendanceServiceError]] = {
    "VALIDATION_ERROR": AttendanceValidationError,
    "EVENT_ID_CONFLICT": AttendanceValidationError,
    "EMPLOYEE_NOT_FOUND": AttendanceEmployeeNotFoundError,
    "EMPLOYEE_INACTIVE": AttendanceEmployeeInactiveError,
    "DEVICE_NOT_FOUND": AttendanceDeviceNotFoundError,
    "DEVICE_INACTIVE": AttendanceDeviceInactiveError,
    "DUPLICATE_ATTENDANCE": DuplicateAttendanceError,
    "ATTENDANCE_ALREADY_COMPLETED": AttendanceAlreadyCompletedError,
}


def _repository() -> SheetsRepository:
    """Return a fresh stateless client; kept as a seam for unit tests."""
    return SheetsRepository()


def _call_repository(callback: Callable[[SheetsRepository], ResultT]) -> ResultT:
    try:
        return callback(_repository())
    except SheetsRepositoryResponseError as exc:
        error_type = ERROR_TYPES.get(exc.code, AttendanceServiceError)
        raise error_type(exc.message) from exc
    except (SheetsRepositoryConnectionError, SheetsRepositoryProtocolError, ValueError) as exc:
        raise AttendanceStorageUnavailableError(
            "Google Sheets persistence is currently unavailable"
        ) from exc


def _parse_timestamp(value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise AttendanceServiceError(
                "Apps Script returned an invalid attendance timestamp"
            ) from exc
    else:
        raise AttendanceServiceError(
            "Apps Script returned an invalid attendance timestamp"
        )
    if parsed.tzinfo is None:
        raise AttendanceServiceError(
            "Apps Script returned a timezone-naive attendance timestamp"
        )
    return parsed.astimezone(VIETNAM_TIMEZONE)


def _optional_float(value: Any) -> float | None:
    return None if value is None else float(value)


def _optional_int(value: Any) -> int | None:
    return None if value is None else int(value)


def _normalize_process_result(record: dict[str, Any]) -> dict[str, Any]:
    try:
        employee = record["employee"]
        return {
            "event_id": str(record["event_id"]),
            "employee": {
                "id": int(employee["id"]),
                "employee_code": str(employee["employee_code"]),
                "full_name": str(employee["full_name"]),
            },
            "device_id": str(record["device_id"]),
            "source": str(record["source"]),
            "attendance_action": str(record["attendance_action"]),
            "confidence": _optional_float(record.get("confidence")),
            "event_time": _parse_timestamp(record["event_time"]),
            "late_minutes": int(record["late_minutes"]),
            "early_leave_minutes": int(record["early_leave_minutes"]),
            "working_minutes": _optional_int(record.get("working_minutes")),
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise AttendanceServiceError(
            "Apps Script returned an invalid attendance result"
        ) from exc


def _normalize_history_item(record: dict[str, Any]) -> dict[str, Any]:
    try:
        return {
            "event_id": str(record["event_id"]),
            "employee_id": int(record["employee_id"]),
            "device_id": str(record["device_id"]),
            "source": str(record["source"]),
            "attendance_action": str(record["attendance_action"]),
            "confidence": _optional_float(record.get("confidence")),
            "event_time": _parse_timestamp(record["event_time"]),
            "late_minutes": int(record["late_minutes"]),
            "early_leave_minutes": int(record["early_leave_minutes"]),
            "working_minutes": _optional_int(record.get("working_minutes")),
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise AttendanceServiceError(
            "Apps Script returned an invalid attendance history item"
        ) from exc


def find_attendance_by_event_id(event_id: str) -> dict[str, Any] | None:
    """Return a stored event so upstream adapters can skip repeated AI work."""
    record = _call_repository(
        lambda repository: repository.find_attendance_by_event_id(event_id)
    )
    return None if record is None else _normalize_process_result(record)


def process_attendance(
    payload: AttendanceEventInput,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Validate the input and let Apps Script atomically apply attendance rules."""
    if now is not None:
        raise AttendanceValidationError(
            "Attendance time overrides are not allowed; Apps Script uses server time"
        )
    record = _call_repository(
        lambda repository: repository.process_attendance(
            event_id=str(payload.event_id),
            employee_id=payload.employee_id,
            device_id=payload.device_id,
            source=payload.source,
            confidence=payload.confidence,
        )
    )
    return _normalize_process_result(record)


def list_attendance(filters: AttendanceHistoryFilters) -> dict[str, Any]:
    """Return contract-shaped attendance history from Google Sheets."""
    result = _call_repository(
        lambda repository: repository.list_attendance(
            page=filters.page,
            page_size=filters.page_size,
            date_from=filters.date_from.isoformat() if filters.date_from else None,
            date_to=filters.date_to.isoformat() if filters.date_to else None,
            employee_id=filters.employee_id,
            device_id=filters.device_id,
            source=filters.source,
        )
    )
    try:
        return {
            "items": [_normalize_history_item(item) for item in result["items"]],
            "page": int(result["page"]),
            "page_size": int(result["page_size"]),
            "total": int(result["total"]),
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise AttendanceServiceError(
            "Apps Script returned an invalid attendance list"
        ) from exc
